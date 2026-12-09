import json
import os
import re
import sys
import tempfile
import tomllib
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.config import config
from app.models.llm_provider import (
    DEFAULT_LLM_PROVIDER_ID,
    LLM_PROVIDER_REGISTRY,
    LLM_PROVIDERS,
    get_llm_provider,
    normalize_provider_override,
)
from app.models.schema import VideoScriptRequest, VideoSocialMetadataRequest
from app.services import llm

RUN_INTEGRATION_TESTS = os.environ.get("MPT_RUN_INTEGRATION_TESTS", "").lower() in {
    "1",
    "true",
    "yes",
}


class TestScriptPromptOptions(unittest.TestCase):
    def test_normalize_text_response_preserves_internal_newlines(self):
        """
        归一化只清理首尾空白，不能删除正文内部的换行。双换行用于区分脚本
        段落，单换行也可能是模型按语义返回的字幕行。
        """
        result = llm._normalize_text_response(
            "\n  第一行\n第二行\n\n第三段  \n",
            "openai",
        )

        self.assertEqual(result, "第一行\n第二行\n\n第三段")

    def test_normalize_text_response_removes_think_blocks(self):
        """
        reasoning 模型可能返回 `<think>...</think>`。脚本生成链路必须只保留
        最终正文，避免思考过程进入字幕和配音。
        """
        result = llm._normalize_text_response(
            "<think>\nI should reason here.\n</think>\n测试成功",
            "minimax",
        )

        self.assertEqual(result, "测试成功")

    def test_normalize_text_response_rejects_think_only_response(self):
        """
        如果模型只返回思考块而没有最终答案，应视为空内容，触发重试或明确错误。
        """
        with self.assertRaises(ValueError):
            llm._normalize_text_response("<think>hidden reasoning</think>", "minimax")

    def test_normalize_text_response_removes_unclosed_think_block(self):
        """
        某些网关可能因为截断只返回未闭合的 `<think>`。这种内容同样不能
        进入最终脚本；如果清理后没有正文，就应该按空响应处理。
        """
        with self.assertRaises(ValueError):
            llm._normalize_text_response("<think>hidden reasoning", "minimax")

    def test_normalize_text_response_removes_reasoning_before_unopened_close(self):
        """
        起始 `<think>` 位于对话模板中时，模型输出只包含推理和闭合标签。
        闭合标签之前的推理不能进入脚本；只有推理时同样按空响应处理。
        """
        result = llm._normalize_text_response(
            "The user wants a sea script. Let me plan.\n</think>\n\n"
            "The ocean is vast.\n\nIt covers our planet.",
            "deepseek",
        )

        self.assertEqual(result, "The ocean is vast.\n\nIt covers our planet.")
        with self.assertRaises(ValueError):
            llm._normalize_text_response("hidden reasoning\n</THINK>\n", "ollama")

    def test_build_script_prompt_appends_advanced_requirements(self):
        """
        高级文案要求只作为附加约束，不替换默认系统提示词。
        这样普通用户不配置时仍然走稳定默认规则，高级用户也能细化风格。
        """
        prompt = llm.build_script_prompt(
            video_subject="咖啡",
            language="zh-CN",
            paragraph_number=3,
            video_script_prompt="语气轻松，面向程序员",
        )

        self.assertIn("# Role: Video Script Generator", prompt)
        self.assertIn("- video subject: 咖啡", prompt)
        self.assertIn("- number of paragraphs: 3", prompt)
        self.assertIn("- language: zh-CN", prompt)
        self.assertIn("# Additional User Requirements:", prompt)
        self.assertIn("语气轻松，面向程序员", prompt)

    def test_custom_system_prompt_keeps_runtime_context(self):
        """
        自定义 system prompt 会替换默认脚本规则，但视频主题、语言、段落数
        仍由服务层统一追加，避免高级用户漏写必要上下文。
        """
        prompt = llm.build_script_prompt(
            video_subject="露营",
            language="en",
            paragraph_number=2,
            custom_system_prompt="Only write cinematic narration.",
        )

        self.assertNotIn("# Role: Video Script Generator", prompt)
        self.assertIn("Only write cinematic narration.", prompt)
        self.assertIn("- video subject: 露营", prompt)
        self.assertIn("- number of paragraphs: 2", prompt)
        self.assertIn("- language: en", prompt)

    def test_generate_script_sends_custom_prompt_to_llm(self):
        captured = {}

        def fake_generate_response(prompt):
            captured["prompt"] = prompt
            return "第一段。\n\n第二段。"

        with patch.object(
            llm, "_generate_response", side_effect=fake_generate_response
        ):
            result = llm.generate_script(
                video_subject="咖啡",
                language="zh-CN",
                paragraph_number=2,
                video_script_prompt="开头更有悬念",
            )

        self.assertEqual(result, "第一段。\n\n第二段。")
        self.assertIn("- number of paragraphs: 2", captured["prompt"])
        self.assertIn("开头更有悬念", captured["prompt"])

    def test_generate_script_reuses_submitted_config_snapshot(self):
        """WebUI 后台任务结束后应用新配置，不能改变正在重试的模型请求。"""
        captured = {}
        app_config = {
            "llm_provider": "openai",
            "openai_api_key": "snapshot-key",
            "openai_model_name": "snapshot-model",
        }

        def fake_generate_response(prompt, app_config=None):
            captured["prompt"] = prompt
            captured["app_config"] = app_config
            return "Snapshot response"

        with patch.object(
            llm, "_generate_response", side_effect=fake_generate_response
        ):
            result = llm.generate_script(
                video_subject="Snapshot test",
                app_config=app_config,
            )

        self.assertEqual(result, "Snapshot response")
        self.assertIs(captured["app_config"], app_config)
        self.assertEqual(captured["app_config"]["openai_api_key"], "snapshot-key")

    def test_generate_script_retries_provider_error_instead_of_using_it_as_narration(self):
        with patch.object(
            llm,
            "_generate_response",
            side_effect=["Error: temporary provider failure", "Real narration."],
        ) as generate_response:
            result = llm.generate_script(video_subject="Coffee")

        self.assertEqual(result, "Real narration.")
        self.assertEqual(generate_response.call_count, 2)

    def test_generate_script_returns_empty_when_provider_always_fails(self):
        with patch.object(
            llm, "_generate_response", return_value="Error: invalid API key"
        ):
            result = llm.generate_script(video_subject="Coffee")

        self.assertEqual(result, "")

    def test_generate_script_does_not_return_stale_quota_error_after_retries(self):
        responses = ["当日额度已消耗完"] + [
            RuntimeError("provider unavailable")
        ] * (llm._max_retries - 1)
        with patch.object(
            llm, "_generate_response", side_effect=responses
        ) as generate_response:
            result = llm.generate_script(video_subject="Coffee")

        self.assertEqual(result, "")
        self.assertEqual(generate_response.call_count, llm._max_retries)

    def test_generate_script_strips_markdown_code_fence(self):
        with patch.object(
            llm,
            "_generate_response",
            return_value="\x60\x60\x60text\n第一段。\n\n第二段。\n\x60\x60\x60",
        ):
            result = llm.generate_script(
                video_subject="テスト",
                paragraph_number=2,
            )

        self.assertEqual(result, "第一段。\n\n第二段。")
        self.assertNotIn("\x60\x60\x60", result)

    def test_generate_script_strips_each_bracket_group_independently(self):
        """
        format_response must remove each [bracket] and (paren) group in
        isolation.  The greedy form [.*] matches from the first opener to
        the *last* closer on the line, silently deleting all text in between.

        Example – greedy bug:
            "[Intro] Great content [end]"  →  "."     (all inner text lost)
        Expected with non-greedy fix:
            "[Intro] Great content [end]"  →  " Great content "
        """

        def fake_generate_response(prompt):
            # Two bracket groups and two paren groups on the same line.
            return (
                "[Scene: Beach] A beautiful day at the [location: ocean].\n\n"
                "Save (at least) 10% of your income (monthly)."
            )

        with patch.object(
            llm, "_generate_response", side_effect=fake_generate_response
        ):
            result = llm.generate_script(video_subject="savings tips", language="en-US")

        # Each bracket / paren group should be gone, but the surrounding words
        # must survive.
        self.assertNotIn("[", result)
        self.assertNotIn("]", result)
        self.assertNotIn("(", result)
        self.assertNotIn(")", result)
        self.assertIn("A beautiful day at the", result)
        self.assertIn("10% of your income", result)

    def test_generate_terms_can_request_script_ordered_keywords(self):
        """
        按文案顺序匹配素材依赖 LLM 返回有序关键词。这里不调用真实模型，
        只验证服务层会把“按脚本叙事顺序输出”的约束写入 prompt，避免
        后续素材下载虽然顺序化，但关键词仍然是全局无序主题词。
        """
        captured = {}

        def fake_generate_response(prompt):
            captured["prompt"] = prompt
            return '["opening city", "middle office", "final sunset"]'

        with patch.object(
            llm, "_generate_response", side_effect=fake_generate_response
        ):
            result = llm.generate_terms(
                video_subject="startup story",
                video_script="First city. Then office. Finally sunset.",
                amount=3,
                match_script_order=True,
            )

        self.assertEqual(result, ["opening city", "middle office", "final sunset"])
        self.assertIn("chronological stock-video search terms", captured["prompt"])
        self.assertIn("same order as the script narration", captured["prompt"])

    def test_generate_terms_returns_empty_list_on_provider_error(self):
        """
        Provider 错误必须保持 generate_terms 的 List[str] 返回契约。

        非空的 ``Error: ...`` 字符串在 Python 中是真值；如果直接返回，任务层
        会把它当成有效关键词，素材下载层随后还可能逐字符发起搜索请求。
        """
        with patch.object(
            llm,
            "_generate_response",
            return_value="Error: invalid API key",
        ):
            result = llm.generate_terms(
                video_subject="startup story",
                video_script="A short startup story.",
            )

        self.assertEqual(result, [])
        self.assertIsInstance(result, list)

    def test_chinese_terms_validate_the_individual_queries_and_limit_their_count(self):
        with patch.object(
            llm,
            "_generate_response",
            side_effect=[
                '["车载导航, city driving", "医生查看X光片"]',
                '["手机导航，电子地图", "医生查看X光片"]',
            ],
        ) as generate_response:
            result = llm.generate_terms(
                video_subject="日常科技",
                video_script="手机可以查路线，医生也可以看 X 光片。",
                amount=2,
                keyword_language="zh",
            )

        self.assertEqual(result, ["手机导航", "电子地图"])
        self.assertEqual(generate_response.call_count, 2)

    def test_generate_terms_retries_non_string_items_in_recovered_json(self):
        """The prose-wrapped JSON recovery path must enforce List[str] too."""
        with patch.object(
            llm,
            "_generate_response",
            side_effect=[
                'Search terms: [123, {"query": "coffee"}]',
                'Search terms: ["coffee beans", "barista tools"]',
            ],
        ) as generate_response:
            result = llm.generate_terms(
                video_subject="Coffee",
                video_script="How to brew coffee.",
            )

        self.assertEqual(result, ["coffee beans", "barista tools"])
        self.assertEqual(generate_response.call_count, 2)

    def test_video_script_request_rejects_invalid_advanced_options(self):
        """
        API 请求模型需要限制高级 prompt 参数，避免外部调用绕过 WebUI
        传入异常段落数或超长提示词，导致模型成本和结果不可控。
        """
        with self.assertRaises(ValidationError):
            VideoScriptRequest(video_subject="咖啡", paragraph_number=0)

        with self.assertRaises(ValidationError):
            VideoScriptRequest(
                video_subject="咖啡",
                video_script_prompt="x" * (llm.MAX_SCRIPT_PROMPT_LENGTH + 1),
            )


class TestLLMConnection(unittest.TestCase):
    def setUp(self):
        self.original_app_config = dict(config.app)

    def tearDown(self):
        config.app.clear()
        config.app.update(self.original_app_config)

    def test_connection_sends_one_minimal_request(self):
        """连接测试只发送一次固定最小请求，不触发脚本生成重试。"""
        with (
            patch.object(llm, "_generate_response", return_value="OK") as generate,
            patch.object(llm, "perf_counter", side_effect=[10.0, 10.25]),
        ):
            result = llm.test_connection()

        generate.assert_called_once_with(
            prompt="Reply with exactly: OK",
            request_timeout=llm.LLM_CONNECTION_TEST_TIMEOUT_SECONDS,
            max_retries=llm.LLM_CONNECTION_TEST_MAX_RETRIES,
        )
        self.assertEqual(result, (True, "", 0.25))

    def test_connection_applies_bounded_timeout_and_disables_sdk_retries(self):
        """连接测试的短超时与禁用重试必须作用到实际 SDK 客户端（issue #1642）。"""
        config.app.update(
            {
                "llm_provider": "openai",
                "openai_api_key": "test-key",
                "openai_model_name": "test-model",
                "openai_base_url": "https://example.test/v1",
            }
        )
        captured = {}

        def create(**kwargs):
            captured.update(kwargs)
            return types.SimpleNamespace(
                chat=types.SimpleNamespace(
                    completions=types.SimpleNamespace(create=lambda **kw: None)
                )
            )

        with patch.object(llm, "OpenAI", side_effect=create):
            llm.test_connection()

        self.assertEqual(
            captured.get("timeout"), llm.LLM_CONNECTION_TEST_TIMEOUT_SECONDS
        )
        self.assertEqual(
            captured.get("max_retries"), llm.LLM_CONNECTION_TEST_MAX_RETRIES
        )

    def test_connection_failure_hint_for_timeout_errors(self):
        """超时/连接失败要附上排查方向，而不是只显示 SDK 原始文案。"""
        with (
            patch.object(
                llm, "_generate_response", return_value="Error: Request timed out."
            ),
            patch.object(llm, "perf_counter", side_effect=[0.0, 5.0]),
        ):
            ok, error, elapsed = llm.test_connection()

        self.assertFalse(ok)
        self.assertEqual(elapsed, 5.0)
        self.assertIn("Request timed out.", error)
        self.assertIn(f"{llm.LLM_CONNECTION_TEST_TIMEOUT_SECONDS:.0f}s", error)
        self.assertIn("reachable", error)
        self.assertIn("proxy", error)

    def test_connection_returns_provider_error(self):
        """Provider 返回错误时应保留可诊断信息，并报告本次请求耗时。"""
        with (
            patch.object(
                llm,
                "_generate_response",
                return_value="Error: invalid API key",
            ),
            patch.object(llm, "perf_counter", side_effect=[20.0, 20.5]),
        ):
            result = llm.test_connection()

        self.assertEqual(result, (False, "invalid API key", 0.5))

    def test_connection_rejects_empty_response(self):
        """极端情况下的空响应应显示明确错误，而不是误报连接成功。"""
        with (
            patch.object(llm, "_generate_response", return_value=""),
            patch.object(llm, "perf_counter", side_effect=[30.0, 31.0]),
        ):
            result = llm.test_connection()

        self.assertEqual(result, (False, "LLM returned an empty response", 1.0))


class TestGenerateResponseTransportLimits(unittest.TestCase):
    def setUp(self):
        self.original_app_config = dict(config.app)

    def tearDown(self):
        config.app.clear()
        config.app.update(self.original_app_config)

    @staticmethod
    def _fake_client():
        """返回一个最小可用客户端，让 `_generate_response` 走完请求分支。"""
        message = types.SimpleNamespace(content="ok")
        choice = types.SimpleNamespace(message=message)
        completion = types.SimpleNamespace(choices=[choice])
        return types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(create=lambda **kwargs: completion)
            )
        )

    def test_transport_limits_forwarded_to_openai_compatible_clients(self):
        """显式传入的超时/重试约束必须作用到全部 OpenAI 兼容客户端。"""
        cases = [
            (
                "openai",
                "OpenAI",
                {
                    "openai_api_key": "test-key",
                    "openai_model_name": "test-model",
                    "openai_base_url": "https://example.test/v1",
                },
            ),
            (
                "azure",
                "AzureOpenAI",
                {
                    "azure_api_key": "test-key",
                    "azure_model_name": "test-model",
                    "azure_base_url": "https://example.test",
                    "azure_api_version": "2024-02-15-preview",
                },
            ),
            (
                "cloudflare",
                "OpenAI",
                {
                    "cloudflare_api_key": "test-key",
                    "cloudflare_model_name": "test-model",
                    "cloudflare_account_id": "test-account",
                    "cloudflare_gateway_id": "test-gateway",
                },
            ),
        ]
        for provider, constructor, settings in cases:
            with self.subTest(provider=provider):
                config.app.update({"llm_provider": provider, **settings})
                with (
                    patch.object(
                        llm,
                        constructor,
                        return_value=self._fake_client(),
                    ) as client_constructor,
                    patch.object(llm, "ChatCompletion", types.SimpleNamespace),
                ):
                    result = llm._generate_response(
                        "hello",
                        request_timeout=12.5,
                        max_retries=0,
                    )

                self.assertEqual(result, "ok", result)
                kwargs = client_constructor.call_args.kwargs
                self.assertEqual(kwargs.get("timeout"), 12.5)
                self.assertEqual(kwargs.get("max_retries"), 0)

    def test_default_generation_keeps_sdk_defaults(self):
        """不传约束时客户端构造参数保持原样，生成链路行为不变。"""
        config.app.update(
            {
                "llm_provider": "openai",
                "openai_api_key": "test-key",
                "openai_model_name": "test-model",
                "openai_base_url": "https://example.test/v1",
            }
        )
        with (
            patch.object(
                llm, "OpenAI", return_value=self._fake_client()
            ) as client_constructor,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("hello")

        self.assertEqual(result, "ok", result)
        client_constructor.assert_called_once_with(
            api_key="test-key",
            base_url="https://example.test/v1",
        )


class TestLiteLLMProvider(unittest.TestCase):
    def setUp(self):
        self.original_app_config = dict(config.app)

    def tearDown(self):
        config.app.clear()
        config.app.update(self.original_app_config)

    def test_current_default_model_names(self):
        """WebUI 与服务层必须共享同一组默认模型，避免展示值和请求值漂移。"""
        self.assertEqual(get_llm_provider("openai").default_model, "gpt-5.5")
        anthropic = get_llm_provider("anthropic")
        self.assertEqual(anthropic.default_model, "claude-sonnet-5")
        self.assertEqual(anthropic.default_base_url, "https://api.anthropic.com/v1/")
        self.assertEqual(anthropic.adapter, "openai_compatible")
        self.assertTrue(anthropic.requires_api_key)
        self.assertEqual(get_llm_provider("aimlapi").default_model, "openai/gpt-5-5")
        self.assertEqual(get_llm_provider("deepseek").default_model, "deepseek-v4-pro")
        self.assertEqual(
            get_llm_provider("modelscope").default_model, "ZhipuAI/GLM-5.2"
        )
        self.assertEqual(
            get_llm_provider("gemini").default_model, "gemini-3.1-pro-preview"
        )
        openrouter = get_llm_provider("openrouter")
        self.assertEqual(openrouter.default_model, "minimax/minimax-m3:free")
        self.assertEqual(openrouter.default_base_url, "https://openrouter.ai/api/v1")
        self.assertEqual(openrouter.adapter, "openai_compatible")
        self.assertTrue(openrouter.requires_api_key)
        api_route = get_llm_provider("api_route")
        self.assertEqual(api_route.default_model, "gpt-5.4-mini")
        self.assertEqual(api_route.default_base_url, "https://www.api-route.com/v1")
        self.assertEqual(api_route.adapter, "openai_compatible")
        self.assertTrue(api_route.requires_api_key)
        cheaperinference = get_llm_provider("cheaperinference")
        self.assertEqual(cheaperinference.default_model, "gpt-5.4-mini")
        self.assertEqual(
            cheaperinference.default_base_url,
            "https://api.cheaperinference.com/v1",
        )
        self.assertEqual(cheaperinference.adapter, "openai_compatible")
        self.assertTrue(cheaperinference.requires_api_key)
        self.assertEqual(
            cheaperinference.api_key_url,
            "https://cheaperinference.com/signup",
        )
        self.assertEqual(
            cheaperinference.model_docs_url,
            "https://cheaperinference.com/#models",
        )
        requesty = get_llm_provider("requesty")
        self.assertEqual(requesty.default_model, "openai/gpt-5.4-mini")
        self.assertEqual(requesty.default_base_url, "https://router.requesty.ai/v1")
        self.assertEqual(requesty.adapter, "openai_compatible")
        self.assertTrue(requesty.requires_api_key)
        self.assertEqual(requesty.api_key_url, "https://app.requesty.ai/api-keys")
        self.assertEqual(requesty.model_docs_url, "https://www.requesty.ai/models")
        futureinfra = get_llm_provider("futureinfra")
        self.assertEqual(futureinfra.default_model, "openai/gpt-6-luna")
        self.assertEqual(futureinfra.default_base_url, "https://futureinfra.ai/v1/ai")
        self.assertEqual(futureinfra.adapter, "openai_compatible")
        self.assertTrue(futureinfra.requires_api_key)
        self.assertEqual(
            futureinfra.api_key_url,
            "https://futureinfra.ai/console/?screen=ai-router",
        )
        self.assertEqual(futureinfra.model_docs_url, "https://futureinfra.ai/ai/")
        yapi = get_llm_provider("yapi")
        self.assertEqual(yapi.default_model, "deepseek/deepseek-v4-flash")
        self.assertEqual(yapi.default_base_url, "https://api.y-api.bestvirtualgoods.com/v1")
        self.assertEqual(yapi.adapter, "openai_compatible")
        self.assertTrue(yapi.requires_api_key)
        self.assertEqual(
            yapi.api_key_url,
            "https://y-api.bestvirtualgoods.com/app/keys",
        )
        self.assertEqual(yapi.model_docs_url, "https://y-api.bestvirtualgoods.com/models")
        opper = get_llm_provider("opper")
        self.assertEqual(opper.default_model, "gpt-5.4-mini")
        self.assertEqual(opper.default_base_url, "https://api.opper.ai/v3/compat")
        self.assertEqual(opper.adapter, "openai_compatible")
        self.assertTrue(opper.requires_api_key)
        self.assertEqual(opper.api_key_url, "https://platform.opper.ai")
        self.assertEqual(opper.model_docs_url, "https://opper.ai/models")
        onomeo = get_llm_provider("onomeo")
        self.assertEqual(onomeo.default_model, "auto")
        self.assertEqual(onomeo.default_base_url, "https://onomeo.com/v1")
        self.assertEqual(onomeo.adapter, "openai_compatible")
        self.assertTrue(onomeo.requires_api_key)
        self.assertEqual(onomeo.api_key_url, "https://onomeo.com/dashboard")
        self.assertEqual(onomeo.model_docs_url, "https://onomeo.com/models")
        empiriolabs = get_llm_provider("empiriolabs")
        self.assertEqual(empiriolabs.default_model, "qwen3-8-flash")
        self.assertEqual(empiriolabs.default_base_url, "https://api.empiriolabs.ai/v1")
        self.assertEqual(empiriolabs.adapter, "openai_compatible")
        self.assertTrue(empiriolabs.requires_api_key)
        self.assertEqual(
            empiriolabs.api_key_url,
            "https://platform.empiriolabs.ai/dashboard/api-keys",
        )
        self.assertEqual(
            empiriolabs.model_docs_url,
            "https://docs.empiriolabs.ai/models-pricing",
        )
        runcrate = get_llm_provider("runcrate")
        self.assertEqual(runcrate.default_model, "deepseek-ai/DeepSeek-V4.1-Flash")
        self.assertEqual(runcrate.default_base_url, "https://api.runcrate.ai/v1")
        self.assertEqual(runcrate.adapter, "openai_compatible")
        self.assertTrue(runcrate.requires_api_key)
        self.assertEqual(
            runcrate.api_key_url,
            "https://www.runcrate.ai/dashboard/api-keys?utm_source=MoneyPrinterTurbo&utm_medium=directory&utm_campaign=gpu_pricing",
        )
        self.assertEqual(
            runcrate.model_docs_url,
            "https://www.runcrate.ai/inference/pricing?utm_source=MoneyPrinterTurbo&utm_medium=directory&utm_campaign=gpu_pricing",
        )
        cloudgpu = get_llm_provider("cloudgpu")
        self.assertEqual(cloudgpu.default_model, "deepseek-v4-flash")
        self.assertEqual(cloudgpu.default_base_url, "https://cloudgpu.app/v1")
        self.assertEqual(cloudgpu.adapter, "openai_compatible")
        self.assertTrue(cloudgpu.requires_api_key)
        self.assertEqual(cloudgpu.api_key_url, "https://cloudgpu.app")
        self.assertEqual(cloudgpu.model_docs_url, "https://cloudgpu.app/v1/models")
        cheapaimodel = get_llm_provider("cheapaimodel")
        self.assertEqual(cheapaimodel.default_model, "deepseek-v4-1-flash")
        self.assertEqual(cheapaimodel.default_base_url, "https://api.cheapaimodel.ai/v1")
        self.assertEqual(cheapaimodel.adapter, "openai_compatible")
        self.assertTrue(cheapaimodel.requires_api_key)
        self.assertEqual(
            cheapaimodel.api_key_url, "https://console.cheapaimodel.ai/keys"
        )
        self.assertEqual(
            cheapaimodel.model_docs_url, "https://cheapaimodel.ai/models"
        )
        uberllm = get_llm_provider("uberllm")
        self.assertEqual(uberllm.default_model, "deepseek/deepseek-v4-flash")
        self.assertEqual(uberllm.default_base_url, "https://api.martllm.com/v1")
        self.assertEqual(uberllm.adapter, "openai_compatible")
        self.assertTrue(uberllm.requires_api_key)
        self.assertEqual(uberllm.api_key_url, "https://martllm.com/signup")
        self.assertEqual(uberllm.model_docs_url, "https://martllm.com/models")
        atmorouter = get_llm_provider("atmorouter")
        self.assertEqual(atmorouter.default_model, "zai/glm-5.3")
        self.assertEqual(atmorouter.default_base_url, "https://atmorouter.dev/v1")
        self.assertEqual(atmorouter.adapter, "openai_compatible")
        self.assertTrue(atmorouter.requires_api_key)
        self.assertEqual(
            atmorouter.api_key_url, "https://atmorouter.dev/dashboard/keys"
        )
        self.assertEqual(atmorouter.model_docs_url, "https://atmorouter.dev/models")
        teamorouter = get_llm_provider("teamorouter")
        self.assertEqual(teamorouter.default_model, "deepseek-v4-flash")
        self.assertEqual(
            teamorouter.default_base_url, "https://api.teamorouter.com/v1"
        )
        self.assertEqual(teamorouter.adapter, "openai_compatible")
        self.assertTrue(teamorouter.requires_api_key)
        self.assertEqual(teamorouter.api_key_url, "https://teamorouter.com/dashboard")
        self.assertEqual(teamorouter.model_docs_url, "https://teamorouter.com/models")
        trustedrouter = get_llm_provider("trustedrouter")
        self.assertEqual(trustedrouter.default_model, "deepseek/deepseek-v4-flash")
        self.assertEqual(
            trustedrouter.default_base_url, "https://api.trustedrouter.com/v1"
        )
        self.assertEqual(trustedrouter.adapter, "openai_compatible")
        self.assertTrue(trustedrouter.requires_api_key)
        self.assertEqual(
            trustedrouter.api_key_url, "https://trustedrouter.com/console/api-keys"
        )
        self.assertEqual(
            trustedrouter.model_docs_url, "https://trustedrouter.com/models"
        )
        llmtr = get_llm_provider("llmtr")
        self.assertEqual(llmtr.default_model, "qwen/qwen3.8-27b-free")
        self.assertEqual(llmtr.default_base_url, "https://llmtr.com/v1")
        self.assertEqual(llmtr.adapter, "openai_compatible")
        self.assertTrue(llmtr.requires_api_key)
        self.assertEqual(llmtr.api_key_url, "https://llmtr.com/dashboard/keys")
        self.assertEqual(llmtr.model_docs_url, "https://llmtr.com/models")
        worldrouter = get_llm_provider("worldrouter")
        self.assertEqual(worldrouter.default_model, "deepseek-v4-flash")
        self.assertEqual(
            worldrouter.default_base_url, "https://inference-api.worldrouter.ai/v1"
        )
        self.assertEqual(worldrouter.adapter, "openai_compatible")
        self.assertTrue(worldrouter.requires_api_key)
        self.assertEqual(
            worldrouter.api_key_url, "https://www.worldrouter.ai/dashboard/api-keys"
        )
        self.assertEqual(
            worldrouter.model_docs_url, "https://www.worldrouter.ai/models"
        )
        impact_relay = get_llm_provider("impact_relay")
        self.assertEqual(impact_relay.default_model, "deepseek-v4.1-flash-free")
        self.assertEqual(
            impact_relay.default_base_url, "https://api.impact-relay.com/v1"
        )
        self.assertEqual(impact_relay.adapter, "openai_compatible")
        self.assertTrue(impact_relay.requires_api_key)
        self.assertEqual(impact_relay.api_key_url, "https://impact-relay.com/api-keys")
        self.assertEqual(impact_relay.model_docs_url, "https://impact-relay.com/models")
        iflytek = get_llm_provider("iflytek")
        self.assertEqual(iflytek.default_model, "spark-x2.5")
        self.assertEqual(
            iflytek.default_base_url,
            "https://maas-api.cn-huabei-1.xf-yun.com/v2",
        )
        self.assertEqual(iflytek.adapter, "openai_compatible")
        self.assertTrue(iflytek.requires_api_key)
        self.assertEqual(iflytek.api_key_url, "https://maas.xfyun.cn/")
        self.assertEqual(iflytek.model_docs_url, "https://maas.xfyun.cn/modelSquare")
        pollinations = get_llm_provider("pollinations")
        self.assertEqual(pollinations.default_model, "openai-fast")
        self.assertEqual(
            pollinations.default_base_url,
            "https://gen.pollinations.ai/v1",
        )
        self.assertTrue(pollinations.requires_api_key)
        self.assertEqual(pollinations.adapter, "openai_compatible")

    def test_provider_defaults_are_not_persisted_as_user_overrides(self):
        """默认值只用于运行和展示，只有不同值才应写入用户配置。"""
        self.assertEqual(
            normalize_provider_override("gpt-5.5", "gpt-5.5"),
            "",
        )
        self.assertEqual(
            normalize_provider_override("  gpt-5.5  ", "gpt-5.5"),
            "",
        )
        self.assertEqual(
            normalize_provider_override("gpt-5.6-custom", "gpt-5.5"),
            "gpt-5.6-custom",
        )

    def test_provider_registry_has_unique_stable_ids(self):
        """Registry 是 Provider 列表的唯一数据源，ID 必须唯一且默认项存在。"""
        provider_ids = [provider.provider_id for provider in LLM_PROVIDER_REGISTRY]

        self.assertEqual(len(provider_ids), len(set(provider_ids)))
        self.assertEqual(len(provider_ids), len(LLM_PROVIDERS))
        self.assertIn(DEFAULT_LLM_PROVIDER_ID, LLM_PROVIDERS)

    def test_provider_registry_preserves_product_group_order(self):
        """下拉顺序按推荐、原厂、聚合平台、本地部署和其它服务排列。"""
        self.assertEqual(
            [provider.provider_id for provider in LLM_PROVIDER_REGISTRY],
            [
                "moonshot",
                "kimi_code",
                "openai",
                "openai_codex",
                "openai_chatgpt",
                "anthropic",
                "gemini",
                "muse_spark",
                "deepseek",
                "qwen",
                "azure",
                "volcengine",
                "grok",
                "minimax",
                "mimo",
                "iflytek",
                "hiapi",
                "apixo",
                "apinebula",
                "jalapeno",
                "modelflare",
                "modelgo",
                "infistar",
                "shengsuanyun",
                "apimart",
                "cloudflare",
                "modelscope",
                "aihubmix",
                "aimlapi",
                "evolink",
                "openrouter",
                "api_route",
                "fluxionai",
                "cheaperinference",
                "requesty",
                "futureinfra",
                "yapi",
                "opper",
                "onomeo",
                "empiriolabs",
                "runcrate",
                "cloudgpu",
                "cheapaimodel",
                "uberllm",
                "atmorouter",
                "teamorouter",
                "trustedrouter",
                "llmtr",
                "worldrouter",
                "impact_relay",
                "ollama",
                "claude_code",
                "opencode",
                "oneapi",
                "litellm",
                "groq",
                "pollinations",
            ],
        )
        self.assertEqual(
            get_llm_provider("gemini").default_label,
            "Google Gemini",
        )
        self.assertEqual(
            get_llm_provider("azure").default_label,
            "Microsoft Azure OpenAI",
        )
        shengsuanyun = get_llm_provider("shengsuanyun")
        self.assertEqual(
            shengsuanyun.api_key_url,
            "https://www.shengsuanyun.com/?from=CH_XUQ4OTSK",
        )
        self.assertEqual(
            shengsuanyun.default_model,
            "deepseek/deepseek-v4-flash",
        )
        apimart = get_llm_provider("apimart")
        self.assertEqual(
            apimart.api_key_url,
            "https://go.apimart.ai/gh-moneyprinterturbo",
        )
        self.assertEqual(apimart.default_model, "gpt-5.6-terra")
        self.assertEqual(apimart.default_base_url, "https://api.apimart.ai/v1")
        muse_spark = get_llm_provider("muse_spark")
        self.assertEqual(
            muse_spark.api_key_url,
            "https://dev.meta.ai/docs/authentication",
        )
        self.assertEqual(muse_spark.default_model, "muse-spark-1.3")
        self.assertEqual(muse_spark.default_base_url, "https://api.meta.ai/v1")
        self.assertEqual(muse_spark.adapter, "openai_compatible")
        openrouter = get_llm_provider("openrouter")
        self.assertEqual(
            openrouter.api_key_url,
            "https://openrouter.ai/settings/keys",
        )
        self.assertEqual(openrouter.default_model, "minimax/minimax-m3:free")
        self.assertEqual(openrouter.default_base_url, "https://openrouter.ai/api/v1")
        api_route = get_llm_provider("api_route")
        self.assertEqual(
            api_route.api_key_url,
            "https://www.api-route.com",
        )
        self.assertEqual(api_route.default_model, "gpt-5.4-mini")
        self.assertEqual(api_route.default_base_url, "https://www.api-route.com/v1")
        self.assertEqual(
            api_route.model_docs_url,
            "https://www.api-route.com/pricing",
        )

    def test_provider_registry_uses_conventional_locale_and_config_keys(self):
        """统一命名规则可避免 WebUI 为每个 Provider 增加硬编码映射。"""
        for provider in LLM_PROVIDER_REGISTRY:
            self.assertEqual(
                provider.label_key,
                f"llm_provider_label.{provider.provider_id}",
            )
            self.assertEqual(
                provider.tips_key,
                f"llm_provider_tips.{provider.provider_id}",
            )
            self.assertEqual(
                provider.config_key("api_key"),
                f"{provider.provider_id}_api_key",
            )

    def test_registry_replaces_deprecated_provider_models(self):
        """历史默认模型应自动迁移，避免升级后继续使用已移除的接入语义。"""
        cloudflare = get_llm_provider("cloudflare")
        gemini = get_llm_provider("gemini")

        self.assertEqual(
            cloudflare.resolve_model_name("@cf/meta/llama-3.1-8b-instruct"),
            "openai/gpt-4.1-mini",
        )
        self.assertEqual(
            gemini.resolve_model_name("gemini-pro"),
            "gemini-3.1-pro-preview",
        )
        self.assertEqual(
            cloudflare.resolve_model_name("anthropic/claude-sonnet-4-5"),
            "anthropic/claude-sonnet-4-5",
        )

        pollinations = get_llm_provider("pollinations")
        self.assertEqual(
            pollinations.resolve_model_name("default"),
            "openai-fast",
        )
        self.assertEqual(
            pollinations.resolve_base_url("https://text.pollinations.ai/openai"),
            "https://gen.pollinations.ai/v1",
        )
        self.assertEqual(
            pollinations.resolve_base_url("https://example.com/v1"),
            "https://example.com/v1",
        )

    def test_provider_tip_templates_accept_registry_defaults(self):
        """所有语言的 Provider 提示模板都必须能安全注入 Registry 默认值。"""
        i18n_dir = Path(__file__).parent.parent.parent / "webui" / "i18n"
        for locale_file in i18n_dir.glob("*.json"):
            translations = json.loads(locale_file.read_text(encoding="utf-8"))[
                "Translation"
            ]
            for provider in LLM_PROVIDER_REGISTRY:
                tips = translations.get(provider.tips_key, "")
                if not tips:
                    continue
                default_endpoint = provider.default_service_endpoint
                rendered = tips.format(
                    api_key_url=provider.effective_api_key_url(),
                    default_model=provider.default_model,
                    default_base_url=provider.effective_default_base_url,
                    model_docs_url=(
                        default_endpoint.model_docs_url
                        if default_endpoint
                        else provider.effective_model_docs_url()
                    ),
                    docker_hint="",
                    **{
                        f"default_{field.config_suffix}": field.default_value
                        for field in provider.extra_fields
                    },
                )
                self.assertNotIn("{default_model}", rendered)
                self.assertNotIn("{default_base_url}", rendered)

    def test_primary_provider_tips_use_consistent_structure(self):
        """中英文配置说明统一展示 API Key、Base URL 和模型名称。"""
        i18n_dir = Path(__file__).parent.parent.parent / "webui" / "i18n"
        for language in ("zh", "en"):
            translations = json.loads(
                (i18n_dir / f"{language}.json").read_text(encoding="utf-8")
            )["Translation"]
            for provider in LLM_PROVIDER_REGISTRY:
                tips = translations[provider.tips_key]
                self.assertTrue(tips.startswith("##### "), provider.provider_id)
                self.assertIn("**API Key**", tips, provider.provider_id)
                self.assertIn("**Base Url**", tips, provider.provider_id)
                self.assertIn("**Model Name**", tips, provider.provider_id)

        zh_kimi_tips = json.loads((i18n_dir / "zh.json").read_text(encoding="utf-8"))[
            "Translation"
        ]["llm_provider_tips.moonshot"]
        self.assertIn("推荐理由：", zh_kimi_tips)
        self.assertIn("视频创作链路匹配", zh_kimi_tips)
        self.assertIn("活动截至 2026 年 12 月 31 日", zh_kimi_tips)
        en_kimi_tips = json.loads((i18n_dir / "en.json").read_text(encoding="utf-8"))[
            "Translation"
        ]["llm_provider_tips.moonshot"]
        self.assertIn("offer ends December 31, 2026", en_kimi_tips)

    def test_required_api_key_providers_have_clickable_entry_points(self):
        """需要密钥的 Provider 必须提供统一申请入口，避免 WebUI 只给出文字。"""
        i18n_dir = Path(__file__).parent.parent.parent / "webui" / "i18n"
        locale_translations = {
            locale_file.stem: json.loads(locale_file.read_text(encoding="utf-8"))[
                "Translation"
            ]
            for locale_file in i18n_dir.glob("*.json")
        }

        for provider in LLM_PROVIDER_REGISTRY:
            if provider.requires_api_key:
                api_key_url = provider.effective_api_key_url()
                self.assertTrue(api_key_url, provider.provider_id)
                self.assertTrue(
                    api_key_url.startswith("https://"),
                    provider.provider_id,
                )
                for language, translations in locale_translations.items():
                    tips_template = translations.get(provider.tips_key, "")
                    if not tips_template:
                        continue
                    default_endpoint = provider.default_service_endpoint
                    tips = tips_template.format(
                        api_key_url=api_key_url,
                        default_model=provider.default_model,
                        default_base_url=provider.effective_default_base_url,
                        model_docs_url=(
                            default_endpoint.model_docs_url
                            if default_endpoint
                            else provider.effective_model_docs_url()
                        ),
                        docker_hint="",
                        **{
                            f"default_{field.config_suffix}": field.default_value
                            for field in provider.extra_fields
                        },
                    )
                    api_key_line = next(
                        line for line in tips.splitlines() if "**API Key**" in line
                    )
                    self.assertIn("](", api_key_line, provider.provider_id)
                    self.assertIn(
                        f"]({api_key_url})",
                        api_key_line,
                        f"{language}: {provider.provider_id}",
                    )

    def test_service_endpoint_registry_references_valid_stable_ids(self):
        """服务区域必须通过唯一稳定 ID 关联，不能依赖链接或展示文案。"""
        for provider in LLM_PROVIDER_REGISTRY:
            endpoint_ids = [
                endpoint.endpoint_id for endpoint in provider.service_endpoints
            ]
            self.assertEqual(
                len(endpoint_ids),
                len(set(endpoint_ids)),
                provider.provider_id,
            )
            if not endpoint_ids:
                self.assertFalse(provider.default_service_endpoint_id)
                self.assertFalse(provider.international_service_endpoint_id)
                continue

            self.assertIn(provider.default_service_endpoint_id, endpoint_ids)
            if provider.international_service_endpoint_id:
                self.assertIn(provider.international_service_endpoint_id, endpoint_ids)

    def test_kimi_service_endpoint_selection_preserves_existing_configs(self):
        """已有 Kimi 配置不能因界面语言变化而被静默切换到另一套账号体系。"""
        provider = get_llm_provider("moonshot")

        china = provider.select_service_endpoint(
            "",
            has_api_key=True,
            prefer_international=True,
        )
        global_endpoint = provider.select_service_endpoint(
            "https://api.moonshot.ai/v1/",
            has_api_key=True,
            prefer_international=False,
        )

        self.assertEqual(china.endpoint_id, "china")
        self.assertEqual(global_endpoint.endpoint_id, "global")
        self.assertIsNone(
            provider.select_service_endpoint(
                "https://gateway.example.com/v1",
                has_api_key=True,
                prefer_international=True,
            )
        )

    def test_kimi_fresh_config_uses_interface_region(self):
        """新配置按界面语言推荐站点，但仍由用户在 WebUI 中明确选择。"""
        provider = get_llm_provider("moonshot")

        china = provider.select_service_endpoint(
            "",
            has_api_key=False,
            prefer_international=False,
        )
        global_endpoint = provider.select_service_endpoint(
            "",
            has_api_key=False,
            prefer_international=True,
        )

        self.assertEqual(china.base_url, "https://api.moonshot.cn/v1")
        self.assertEqual(global_endpoint.base_url, "https://api.moonshot.ai/v1")
        self.assertIn("platform.kimi.ai", global_endpoint.api_key_url)

    def test_kimi_endpoint_selection_does_not_depend_on_marketing_url(self):
        """更新推广参数不能改变国际站的业务选择结果。"""
        provider = get_llm_provider("moonshot")
        global_endpoint = replace(
            provider.international_service_endpoint,
            api_key_url="https://platform.kimi.ai/?new-tracking=1",
        )
        updated_provider = replace(
            provider,
            service_endpoints=tuple(
                global_endpoint if endpoint.endpoint_id == "global" else endpoint
                for endpoint in provider.service_endpoints
            ),
        )

        selected = updated_provider.select_service_endpoint(
            "",
            has_api_key=False,
            prefer_international=True,
        )

        self.assertEqual(selected.endpoint_id, "global")
        self.assertEqual(selected.api_key_url, global_endpoint.api_key_url)

    def test_example_config_does_not_duplicate_registry_defaults(self):
        """示例配置只保存用户覆盖值，默认模型和地址由 Registry 唯一维护。"""
        config_path = Path(__file__).parent.parent.parent / "config.example.toml"
        app_config = tomllib.loads(config_path.read_text(encoding="utf-8"))["app"]

        for provider in LLM_PROVIDER_REGISTRY:
            if provider.default_model:
                self.assertEqual(
                    app_config.get(provider.config_key("model_name"), ""),
                    "",
                    provider.provider_id,
                )
            if provider.effective_default_base_url:
                self.assertEqual(
                    app_config.get(provider.config_key("base_url"), ""),
                    "",
                    provider.provider_id,
                )
            for field in provider.extra_fields:
                if field.default_value:
                    self.assertEqual(
                        app_config.get(provider.config_key(field.config_suffix), ""),
                        "",
                        provider.provider_id,
                    )

    def test_removed_ernie_provider_is_unsupported(self):
        """移除 ERNIE 后，遗留配置应返回明确错误，不再发起旧 OAuth 请求。"""
        config.app["llm_provider"] = "ernie"

        with patch.object(llm, "OpenAI") as openai_client:
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("unsupported llm provider", result)

    def test_pollinations_requires_api_key_before_request(self):
        """新统一 API 要求鉴权，缺少 Key 时不得发送匿名生成请求。"""
        config.app.update(
            {
                "llm_provider": "pollinations",
                "pollinations_api_key": "",
                "pollinations_base_url": "",
                "pollinations_model_name": "",
            }
        )

        with patch.object(llm, "OpenAI") as openai_client:
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_pollinations_uses_unified_openai_compatible_api(self):
        """历史地址和模型名应自动迁移，并通过统一 Chat Completions API 调用。"""
        config.app.update(
            {
                "llm_provider": "pollinations",
                "pollinations_api_key": "pollinations-test-key",
                "pollinations_base_url": "https://text.pollinations.ai/openai/",
                "pollinations_model_name": "default",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\npollinations")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="pollinations-test-key",
            base_url="https://gen.pollinations.ai/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "openai-fast",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\npollinations")

    def test_anthropic_uses_openai_compatible_chat_completions(self):
        """Claude 走 Anthropic 的 OpenAI 兼容端点，不需要额外适配器分支。"""
        config.app.update(
            {
                "llm_provider": "anthropic",
                "anthropic_api_key": "anthropic-test-key",
                "anthropic_base_url": "",
                "anthropic_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nclaude")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="anthropic-test-key",
            base_url="https://api.anthropic.com/v1/",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "claude-sonnet-5",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nclaude")

    def test_gemini_uses_google_genai_client(self):
        """Gemini 适配器应通过新版 SDK 的统一 Client 发起内容生成请求。"""
        config.app.update(
            {
                "llm_provider": "gemini",
                "gemini_api_key": "gemini-test-key",
                "gemini_base_url": "",
                "gemini_model_name": "gemini-test-model",
            }
        )
        captured = {}

        class FakeModels:
            def generate_content(self, **kwargs):
                captured.update(kwargs)
                return types.SimpleNamespace(text="hello\ngemini")

        class FakeClient:
            def __init__(self, **kwargs):
                captured["client_kwargs"] = kwargs
                self.models = FakeModels()

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                captured["closed"] = True

        with patch("google.genai.Client", FakeClient):
            result = llm._generate_response("Say hello")

        self.assertEqual(result, "hello\ngemini")
        self.assertEqual(
            captured["client_kwargs"],
            {"api_key": "gemini-test-key", "http_options": None},
        )
        self.assertEqual(captured["model"], "gemini-test-model")
        self.assertEqual(captured["contents"], "Say hello")
        self.assertEqual(captured["config"].max_output_tokens, 2048)
        self.assertTrue(captured["closed"])

    def test_cloudflare_requires_account_id_before_request(self):
        """Cloudflare 缺少 Account ID 时应在本地失败，不发送无效请求。"""
        config.app.update(
            {
                "llm_provider": "cloudflare",
                "cloudflare_api_key": "test-token",
                "cloudflare_account_id": "",
                "cloudflare_model_name": "",
            }
        )

        with patch.object(llm, "OpenAI") as openai_client:
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("account_id is not set", result)

    def test_cloudflare_uses_ai_gateway_openai_endpoint(self):
        """Cloudflare Provider 必须走 AI Gateway，不再调用 Workers AI 接口。"""
        config.app.update(
            {
                "llm_provider": "cloudflare",
                "cloudflare_api_key": "cloudflare-token",
                "cloudflare_account_id": "account-123",
                "cloudflare_gateway_id": "",
                "cloudflare_model_name": "",
            }
        )

        fake_response = types.SimpleNamespace(
            choices=[
                types.SimpleNamespace(
                    message=types.SimpleNamespace(content="gateway\nresponse")
                )
            ]
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                return fake_response

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="cloudflare-token",
            base_url=(
                "https://api.cloudflare.com/client/v4/accounts/account-123/ai/v1"
            ),
            default_headers={"cf-aig-gateway-id": "default"},
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "openai/gpt-4.1-mini",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "gateway\nresponse")

    def _use_litellm_provider(self, model_name="openai/gpt-4o-mini"):
        config.app["llm_provider"] = "litellm"
        config.app["litellm_model_name"] = model_name

    def test_litellm_provider_returns_normalized_text(self):
        """
        验证 LiteLLM provider 的主路径不依赖真实网络和私有 API key。

        这里用 fake module 注入 `sys.modules`，直接覆盖动态 import 的
        `litellm.completion()`，确保测试稳定覆盖 `_generate_response()` 里的
        litellm 分支。
        """
        self._use_litellm_provider()

        fake_litellm = types.SimpleNamespace()

        def _completion(**kwargs):
            self.assertEqual(kwargs["model"], "openai/gpt-4o-mini")
            self.assertEqual(
                kwargs["messages"], [{"role": "user", "content": "Say hello"}]
            )
            self.assertTrue(kwargs["drop_params"])
            message = types.SimpleNamespace(content="hello\nworld")
            choice = types.SimpleNamespace(message=message)
            return types.SimpleNamespace(choices=[choice])

        fake_litellm.completion = _completion

        with patch.dict(sys.modules, {"litellm": fake_litellm}):
            result = llm._generate_response("Say hello")

        self.assertEqual(result, "hello\nworld")

    def test_litellm_provider_uses_registry_default_model(self):
        self._use_litellm_provider(model_name="")

        fake_litellm = types.SimpleNamespace()

        def _completion(**kwargs):
            self.assertEqual(kwargs["model"], "openai/gpt-6-luna")
            message = types.SimpleNamespace(content="default model")
            choice = types.SimpleNamespace(message=message)
            return types.SimpleNamespace(choices=[choice])

        fake_litellm.completion = _completion

        with patch.dict(sys.modules, {"litellm": fake_litellm}):
            result = llm._generate_response("test")

        self.assertEqual(result, "default model")

    def test_litellm_provider_handles_empty_response(self):
        self._use_litellm_provider()

        fake_litellm = types.SimpleNamespace(
            completion=lambda **kwargs: types.SimpleNamespace(choices=[])
        )

        with patch.dict(sys.modules, {"litellm": fake_litellm}):
            result = llm._generate_response("test")

        self.assertIn("Error:", result)
        self.assertIn("returned empty response", result)

    def test_litellm_provider_handles_empty_message(self):
        """
        某些 OpenAI-compatible 网关在内容过滤或安全拦截时会返回
        HTTP 200，但 `choices[0].message` 为 None。这里必须返回
        可诊断的错误，而不是抛出 AttributeError。
        """
        self._use_litellm_provider()

        fake_litellm = types.SimpleNamespace(
            completion=lambda **kwargs: types.SimpleNamespace(
                choices=[types.SimpleNamespace(message=None)]
            )
        )

        with patch.dict(sys.modules, {"litellm": fake_litellm}):
            result = llm._generate_response("test")

        self.assertIn("Error:", result)
        self.assertIn("returned empty message", result)

    def test_sanitize_error_message_redacts_url_credentials_and_query_tokens(self):
        message = (
            "request failed for "
            "https://myuser:mypassword@proxy.example.com/v1/chat"
            "?api_key=secret-key&token=secret-token&safe=value"
        )

        result = llm._sanitize_error_message(message)

        self.assertIn("https://***:***@proxy.example.com", result)
        self.assertIn("api_key=***", result)
        self.assertIn("token=***", result)
        self.assertIn("safe=value", result)
        self.assertNotIn("myuser", result)
        self.assertNotIn("mypassword", result)
        self.assertNotIn("secret-key", result)
        self.assertNotIn("secret-token", result)

    def test_sanitize_error_message_redacts_token_only_url_userinfo(self):
        # Gateways commonly accept the API token as the URL username with no
        # password, e.g. https://<token>@gateway/v1.
        message = (
            "Connection error to https://sk-live-SECRET@gw.example.com/v1/chat; "
            "see https://gw.example.com/status?page=1 or ops@example.com"
        )

        result = llm._sanitize_error_message(message)

        self.assertIn("https://***:***@gw.example.com/v1/chat", result)
        self.assertNotIn("sk-live-SECRET", result)
        self.assertIn("https://gw.example.com/status?page=1", result)
        self.assertIn("ops@example.com", result)

    def test_openai_provider_error_redacts_embedded_base_url_credentials(self):
        """
        自定义 OpenAI-compatible base_url 可能包含代理网关的 user:pass。
        SDK 抛错时常会把 URL 带回异常信息，这里验证最终返回给 WebUI/API 的
        `Error:` 文案不会泄露这些凭据。
        """
        config.app["llm_provider"] = "groq"
        config.app["groq_api_key"] = "groq-key"
        config.app["groq_model_name"] = "openai/gpt-oss-120b"
        config.app["groq_base_url"] = (
            "https://myuser:mypassword@proxy.example.com/openai/v1"
        )

        class FakeCompletions:
            def create(self, **kwargs):
                raise RuntimeError(
                    "connection failed: "
                    "https://myuser:mypassword@proxy.example.com/openai/v1"
                    "?access_token=secret-token"
                )

        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=FakeCompletions())
        )

        with patch.object(llm, "OpenAI", return_value=fake_client):
            result = llm._generate_response("test")

        self.assertIn("Error:", result)
        self.assertIn("https://***:***@proxy.example.com", result)
        self.assertIn("access_token=***", result)
        self.assertNotIn("myuser", result)
        self.assertNotIn("mypassword", result)
        self.assertNotIn("secret-token", result)

    def test_openai_provider_still_uses_existing_path(self):
        config.app["llm_provider"] = "openai"
        config.app["openai_api_key"] = ""
        config.app["openai_base_url"] = "https://api.openai.com/v1"
        config.app["openai_model_name"] = "gpt-4o-mini"

        result = llm._generate_response("test")

        self.assertIn("Error:", result)
        self.assertIn("api_key is not set", result)
        self.assertNotIn("litellm", result.lower())

    def _use_qwen_provider(self):
        config.app["llm_provider"] = "qwen"
        config.app["qwen_api_key"] = "qwen-key"
        config.app["qwen_model_name"] = "qwen-max"

    def _patch_dashscope_generation(self, response):
        class FakeGenerationResponse(dict):
            """dict de resposta que também aceita atributos como status_code."""

        fake_response = FakeGenerationResponse(response)
        fake_response.status_code = response.get("status_code", 200)
        fake_dashscope = types.SimpleNamespace(
            api_key="",
            Generation=types.SimpleNamespace(call=lambda **kwargs: fake_response),
        )
        fake_dashscope_response = types.SimpleNamespace(
            GenerationResponse=FakeGenerationResponse
        )

        return patch.dict(
            sys.modules,
            {
                "dashscope": fake_dashscope,
                "dashscope.api_entities": types.SimpleNamespace(),
                "dashscope.api_entities.dashscope_response": fake_dashscope_response,
            },
        )

    def test_qwen_provider_reads_chat_choices_content(self):
        """
        DashScope chat 模式会把文本放在 `output.choices[0].message.content`。
        这里覆盖 issue #966 报告的 `output.text is None` 场景，避免再次触发
        `'NoneType' object has no attribute 'replace'`。
        """
        self._use_qwen_provider()
        response = {
            "output": {
                "text": None,
                "choices": [{"message": {"content": "你好\n世界"}}],
            }
        }

        with self._patch_dashscope_generation(response):
            result = llm._generate_response("Say hello")

        self.assertEqual(result, "你好\n世界")

    def test_qwen_provider_falls_back_to_output_text(self):
        """保留旧 DashScope completion 响应结构的兼容路径。"""
        self._use_qwen_provider()
        response = {"output": {"text": "旧格式\n响应"}}

        with self._patch_dashscope_generation(response):
            result = llm._generate_response("Say hello")

        self.assertEqual(result, "旧格式\n响应")

    def test_qwen_provider_reports_empty_text(self):
        """Qwen 空响应应返回可诊断错误，而不是底层 AttributeError。"""
        self._use_qwen_provider()
        response = {
            "output": {"text": None, "choices": [{"message": {"content": None}}]}
        }

        with self._patch_dashscope_generation(response):
            result = llm._generate_response("Say hello")

        self.assertIn("Error:", result)
        self.assertIn("returned empty text content", result)
        self.assertNotIn("NoneType", result)

    def test_qwen_provider_reports_empty_choices(self):
        """Qwen chat 响应 choices 为空时应返回明确错误。"""
        self._use_qwen_provider()
        response = {"output": {"text": None, "choices": []}}

        with self._patch_dashscope_generation(response):
            result = llm._generate_response("Say hello")

        self.assertIn("Error:", result)
        self.assertIn("returned empty choices", result)
        self.assertNotIn("NoneType", result)

    def test_qwen_concurrent_snapshots_keep_their_own_api_keys(self):
        class FakeGenerationResponse(dict):
            status_code = 200

        barrier = Barrier(2, timeout=5)
        calls = {}
        fake_dashscope = types.SimpleNamespace(api_key="unrelated-global-key")

        def call(**kwargs):
            barrier.wait()
            prompt = kwargs["messages"][0]["content"]
            calls[prompt] = kwargs.get("api_key")
            return FakeGenerationResponse({"output": {"text": prompt}})

        fake_dashscope.Generation = types.SimpleNamespace(call=call)
        modules = {
            "dashscope": fake_dashscope,
            "dashscope.api_entities": types.SimpleNamespace(),
            "dashscope.api_entities.dashscope_response": types.SimpleNamespace(
                GenerationResponse=FakeGenerationResponse
            ),
        }
        with patch.dict(sys.modules, modules), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(
                llm._generate_response,
                "first prompt",
                {"llm_provider": "qwen", "qwen_api_key": "first-key"},
            )
            second = pool.submit(
                llm._generate_response,
                "second prompt",
                {"llm_provider": "qwen", "qwen_api_key": "second-key"},
            )
            self.assertEqual(first.result(), "first prompt")
            self.assertEqual(second.result(), "second prompt")

        self.assertEqual(
            calls, {"first prompt": "first-key", "second prompt": "second-key"}
        )
        self.assertEqual(fake_dashscope.api_key, "unrelated-global-key")

    def test_apimart_provider_uses_unwrapped_openai_compatible_endpoint(self):
        """
        APIMart 文档同时展示 `/api/v1` 和 `/v1` 两组入口。前者的示例响应
        带有 code/data 外层包装，OpenAI SDK 无法直接从顶层读取 choices；
        LLM Provider 必须使用标准 `/v1` 地址，才能复用现有响应解析链路。
        """
        config.app["llm_provider"] = "apimart"
        config.app["apimart_api_key"] = "apimart-key"
        config.app["apimart_base_url"] = ""
        config.app["apimart_model_name"] = ""

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\napimart")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="apimart-key",
            base_url="https://api.apimart.ai/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "gpt-5.6-terra",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\napimart")

    def test_aihubmix_provider_uses_openai_compatible_client(self):
        """
        AIHubMix 是 OpenAI-compatible 网关。这里用 fake OpenAI client
        验证独立 Provider 会使用 Registry 中的默认地址和模型，避免真实网络
        或私有 API Key 影响测试稳定性。
        """
        config.app["llm_provider"] = "aihubmix"
        config.app["aihubmix_api_key"] = "aihubmix-key"
        config.app["aihubmix_base_url"] = ""
        config.app["aihubmix_model_name"] = ""

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\naihubmix")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="aihubmix-key",
            base_url="https://aihubmix.com/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "gpt-5.4-mini",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\naihubmix")

    def test_aimlapi_provider_uses_openai_compatible_client(self):
        config.app["llm_provider"] = "aimlapi"
        config.app["aimlapi_api_key"] = "aimlapi-key"
        config.app["aimlapi_base_url"] = ""
        config.app["aimlapi_model_name"] = ""

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\naimlapi")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="aimlapi-key",
            base_url="https://api.aimlapi.com/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "openai/gpt-5-5",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\naimlapi")

    def test_evolink_provider_uses_openai_compatible_client(self):
        """
        EvoLink exposes OpenAI-compatible Chat Completions at direct.evolink.ai.
        The provider should keep its own default endpoint and model instead of
        requiring users to overload the generic OpenAI settings.
        """
        config.app["llm_provider"] = "evolink"
        config.app["evolink_api_key"] = "evolink-key"
        config.app["evolink_base_url"] = ""
        config.app["evolink_model_name"] = ""

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nevolink")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="evolink-key",
            base_url="https://direct.evolink.ai/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "gpt-5.5",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nevolink")

    def test_iflytek_provider_uses_openai_compatible_client(self):
        """
        iFlytek Astron MaaS serves Spark over OpenAI-compatible Chat Completions.
        Pay-as-you-go is the default; a Token Plan base URL saved by the user
        must be used as-is because keys from one plan do not work on the other.
        """
        config.app["llm_provider"] = "iflytek"
        config.app["iflytek_api_key"] = "iflytek-key"
        config.app["iflytek_model_name"] = ""

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\niflytek")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        for configured_base_url, expected_base_url in (
            ("", "https://maas-api.cn-huabei-1.xf-yun.com/v2"),
            (
                "https://maas-token-api.cn-huabei-1.xf-yun.com/v2",
                "https://maas-token-api.cn-huabei-1.xf-yun.com/v2",
            ),
        ):
            with self.subTest(base_url=configured_base_url):
                config.app["iflytek_base_url"] = configured_base_url
                fake_completions = FakeCompletions()
                fake_client = types.SimpleNamespace(
                    chat=types.SimpleNamespace(completions=fake_completions)
                )

                with (
                    patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
                    patch.object(llm, "ChatCompletion", types.SimpleNamespace),
                ):
                    result = llm._generate_response("Say hello")

                openai_client.assert_called_once_with(
                    api_key="iflytek-key",
                    base_url=expected_base_url,
                )
                self.assertEqual(
                    fake_completions.kwargs,
                    {
                        "model": "spark-x2.5",
                        "messages": [{"role": "user", "content": "Say hello"}],
                    },
                )
                self.assertEqual(result, "hello\niflytek")
    def test_openrouter_provider_uses_openai_compatible_client(self):
        """
        OpenRouter exposes OpenAI-compatible Chat Completions through one
        unified endpoint. The default model stays on a currently free text model
        suitable for script and keyword generation.
        """
        config.app["llm_provider"] = "openrouter"
        config.app["openrouter_api_key"] = "openrouter-key"
        config.app["openrouter_base_url"] = ""
        config.app["openrouter_model_name"] = ""

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nopenrouter")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="openrouter-key",
            base_url="https://openrouter.ai/api/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "minimax/minimax-m3:free",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nopenrouter")

    def test_api_route_provider_uses_openai_compatible_client(self):
        """
        API Route exposes OpenAI-compatible Chat Completions through one
        unified endpoint with intelligent routing and high availability.
        """
        config.app["llm_provider"] = "api_route"
        config.app["api_route_api_key"] = "api-route-key"
        config.app["api_route_base_url"] = ""
        config.app["api_route_model_name"] = ""

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\napi_route")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="api-route-key",
            base_url="https://www.api-route.com/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "gpt-5.4-mini",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\napi_route")

    def test_volcengine_provider_uses_openai_compatible_client(self):
        """
        VolcEngine Ark 暴露 OpenAI-compatible Chat Completions。
        这里用 fake OpenAI client 覆盖 provider 默认地址和默认模型，
        避免真实网络或私有 API key 影响测试稳定性。
        """
        config.app["llm_provider"] = "volcengine"
        config.app["volcengine_api_key"] = "volcengine-key"
        config.app["volcengine_base_url"] = ""
        config.app["volcengine_model_name"] = ""

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nvolcengine")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="volcengine-key",
            base_url="https://ark.cn-beijing.volces.com/api/v3",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "doubao-seed-2-1-turbo-260628",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nvolcengine")

    def test_grok_provider_still_uses_existing_path(self):
        config.app["llm_provider"] = "grok"
        config.app["grok_api_key"] = ""
        config.app["grok_base_url"] = "https://api.x.ai/v1"
        config.app["grok_model_name"] = "grok-4.3"

        result = llm._generate_response("test")

        self.assertIn("Error:", result)
        self.assertIn("api_key is not set", result)
        self.assertNotIn("litellm", result.lower())

    def test_groq_provider_requires_api_key(self):
        config.app["llm_provider"] = "groq"
        config.app["groq_api_key"] = ""
        config.app["groq_base_url"] = "https://api.groq.com/openai/v1"
        config.app["groq_model_name"] = "openai/gpt-oss-120b"

        result = llm._generate_response("test")

        self.assertIn("Error:", result)
        self.assertIn("api_key is not set", result)
        self.assertNotIn("litellm", result.lower())

    def test_groq_provider_uses_default_base_url(self):
        config.app["llm_provider"] = "groq"
        config.app["groq_api_key"] = "groq-test-key"
        config.app["groq_base_url"] = ""
        config.app["groq_model_name"] = "openai/gpt-oss-120b"

        fake_response = types.SimpleNamespace(
            choices=[
                types.SimpleNamespace(
                    message=types.SimpleNamespace(content="hello\ngroq")
                )
            ]
        )
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(create=lambda **kwargs: fake_response)
            )
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="groq-test-key",
            base_url="https://api.groq.com/openai/v1",
        )
        self.assertEqual(result, "hello\ngroq")

    def _use_ollama_provider(self, base_url=""):
        config.app["llm_provider"] = "ollama"
        config.app["ollama_api_key"] = ""
        config.app["ollama_base_url"] = base_url
        config.app["ollama_model_name"] = "llama3"

    def _call_ollama_generate_response(self):
        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nollama")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        return openai_client, fake_completions, result

    def test_ollama_default_base_url_uses_localhost_outside_container(self):
        """
        普通本机运行时，Ollama 默认仍然使用 localhost，避免影响已有用户。
        """
        self._use_ollama_provider()

        with patch.object(config, "is_running_in_container", return_value=False):
            openai_client, fake_completions, result = (
                self._call_ollama_generate_response()
            )

        self.assertEqual(
            openai_client.call_args.kwargs,
            {"api_key": "ollama", "base_url": "http://localhost:11434/v1"},
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "llama3",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nollama")

    def test_ollama_default_base_url_uses_host_gateway_inside_container(self):
        """
        容器内运行时，localhost 指向容器自身；默认改为 host.docker.internal，
        方便 Docker Desktop 用户访问宿主机上的 Ollama。
        """
        self._use_ollama_provider()

        with (
            patch.object(config, "is_running_in_container", return_value=True),
            patch.object(config, "_can_resolve_hostname", return_value=True),
        ):
            openai_client, fake_completions, result = (
                self._call_ollama_generate_response()
            )

        self.assertEqual(
            openai_client.call_args.kwargs,
            {"api_key": "ollama", "base_url": "http://host.docker.internal:11434/v1"},
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "llama3",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nollama")

    def test_ollama_default_base_url_falls_back_to_container_gateway(self):
        """
        原生 Linux Docker 里不一定能解析 host.docker.internal。此时使用容器
        默认网关作为兜底地址，比直接返回不可解析的 hostname 更稳。
        """
        self._use_ollama_provider()

        with (
            patch.object(config, "is_running_in_container", return_value=True),
            patch.object(config, "_can_resolve_hostname", return_value=False),
            patch.object(
                config, "get_container_default_gateway_ip", return_value="172.17.0.1"
            ),
        ):
            openai_client, fake_completions, result = (
                self._call_ollama_generate_response()
            )

        self.assertEqual(
            openai_client.call_args.kwargs,
            {"api_key": "ollama", "base_url": "http://172.17.0.1:11434/v1"},
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "llama3",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nollama")

    def test_ollama_explicit_base_url_takes_precedence(self):
        """
        用户手动配置的 ollama_base_url 优先级最高，不受容器检测影响。
        """
        self._use_ollama_provider(base_url="http://ollama:11434/v1")

        with patch.object(config, "is_running_in_container", return_value=True):
            openai_client, fake_completions, result = (
                self._call_ollama_generate_response()
            )

        self.assertEqual(
            openai_client.call_args.kwargs,
            {"api_key": "ollama", "base_url": "http://ollama:11434/v1"},
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "llama3",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nollama")

    def test_mimo_provider_uses_openai_compatible_client(self):
        """
        MiMo 官方接口兼容 OpenAI Chat Completions 协议。这里用 fake OpenAI
        client 验证 provider 会使用 MiMo 独立配置和默认 base_url，不依赖
        真实网络或私有 API Key。
        """
        config.app["llm_provider"] = "mimo"
        config.app["mimo_api_key"] = "mimo-key"
        config.app["mimo_base_url"] = ""
        config.app["mimo_model_name"] = ""

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nmimo")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="mimo-key",
            base_url="https://api.xiaomimimo.com/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "mimo-v2.5-pro",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nmimo")

    def test_azure_provider_uses_azure_client_directly(self):
        """
        Azure OpenAI 的鉴权、endpoint 和 api-version 都由 AzureOpenAI 客户端处理。
        这个测试覆盖 issue #892：azure 分支必须直接调用 AzureOpenAI 创建的客户端，
        不能继续落入普通 OpenAI-compatible 分支，否则会丢失 Azure 专用请求配置。
        """
        config.app["llm_provider"] = "azure"
        config.app["azure_api_key"] = "azure-key"
        config.app["azure_base_url"] = "https://example.openai.azure.com"
        config.app["azure_model_name"] = "gpt-4o-mini"
        config.app["azure_api_version"] = "2024-02-15-preview"

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nazure")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(llm, "AzureOpenAI", return_value=fake_client) as azure_client,
            patch.object(llm, "OpenAI") as openai_client,
            patch.object(llm, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        azure_client.assert_called_once_with(
            api_key="azure-key",
            api_version="2024-02-15-preview",
            azure_endpoint="https://example.openai.azure.com",
        )
        openai_client.assert_not_called()
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nazure")

    def test_unsupported_provider_returns_clear_error(self):
        config.app["llm_provider"] = "g" + "4f"

        result = llm._generate_response("test")

        self.assertIn("Error:", result)
        self.assertIn("unsupported llm provider", result)


class TestClaudeCodeProvider(unittest.TestCase):
    """claude_code Provider 通过本机 claude CLI 调用订阅账号，不走 HTTP API。"""

    def setUp(self):
        self.original_app_config = dict(config.app)
        config.app["llm_provider"] = "claude_code"
        config.app["claude_code_model_name"] = ""
        config.app["claude_code_cli_path"] = ""
        config.app["claude_code_timeout"] = ""

    def tearDown(self):
        config.app.clear()
        config.app.update(self.original_app_config)

    @staticmethod
    def _completed(stdout="", stderr="", returncode=0):
        return types.SimpleNamespace(
            stdout=stdout, stderr=stderr, returncode=returncode
        )

    @staticmethod
    def _cli_payload(result, is_error=False):
        return json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": is_error,
                "result": result,
            }
        )

    # ------------------------------------------------------------- success
    def test_successful_generation_returns_cli_result_text(self):
        """CLI 返回的 JSON 中只有 result 是正文，其余字段不应泄漏到脚本里。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._cli_payload("Hello world")),
            ) as run,
        ):
            self.assertEqual(llm._generate_response("write something"), "Hello world")

        command = run.call_args.args[0]
        self.assertEqual(command[0], "/usr/bin/claude")
        self.assertIn("-p", command)
        self.assertEqual(
            run.call_args.kwargs["timeout"], llm.CLAUDE_CODE_DEFAULT_TIMEOUT
        )

    def test_generation_disables_tools_and_user_customizations(self):
        """纯文本生成必须关闭全部工具和用户级定制，避免读写文件或加载 skills。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._cli_payload("ok")),
            ) as run,
        ):
            llm._generate_response("write something")

        command = run.call_args.args[0]
        self.assertIn("--tools", command)
        self.assertEqual(command[command.index("--tools") + 1], "")
        self.assertIn("--safe-mode", command)
        self.assertIn("--system-prompt", command)
        self.assertEqual(
            command[command.index("--system-prompt") + 1],
            llm.CLAUDE_CODE_SYSTEM_PROMPT,
        )

    def test_prompt_is_sent_through_stdin_not_argv(self):
        """Windows 上 npm 安装的 claude 是 claude.cmd，cmd.exe 会在第一个换行处截断
        参数，多行 prompt 及其后的隔离参数都会丢失，因此 prompt 必须走 stdin。"""
        prompt = "# Role: Generator\n\n## Goals:\nwrite something"
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._cli_payload("ok")),
            ) as run,
        ):
            llm._generate_response(prompt)

        command = run.call_args.args[0]
        self.assertFalse(any("\n" in arg for arg in command))
        self.assertNotIn(prompt, command)
        self.assertEqual(run.call_args.kwargs["input"], prompt)

    def test_model_name_is_only_passed_when_configured(self):
        """模型名留空时应沿用 CLI 默认模型，而不是硬编码一个可能失效的 ID。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._cli_payload("ok")),
            ) as run,
        ):
            llm._generate_response("write something")
            self.assertNotIn("--model", run.call_args.args[0])

            config.app["claude_code_model_name"] = "claude-opus-5"
            llm._generate_response("write something")
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("--model") + 1], "claude-opus-5")

    # ------------------------------------------------- credential isolation
    def test_conflicting_credentials_are_removed_from_subprocess_env(self):
        """环境里的 API Key 会让 CLI 绕过订阅登录并产生 API 计费，必须剔除。"""
        polluted = {
            "PATH": "/usr/bin",
            "ANTHROPIC_API_KEY": "sk-ant-api03-should-not-be-used",
            "ANTHROPIC_BASE_URL": "https://proxy.example.com",
            "CLAUDE_CODE_USE_BEDROCK": "1",
            "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-subscription",
        }
        env, removed = llm.build_claude_code_env(polluted)

        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("ANTHROPIC_BASE_URL", env)
        self.assertNotIn("CLAUDE_CODE_USE_BEDROCK", env)
        # 订阅令牌是容器内唯一的鉴权方式，必须保留。
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "sk-ant-oat01-subscription")
        self.assertEqual(env["PATH"], "/usr/bin")
        self.assertCountEqual(
            removed,
            ["ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK"],
        )

    def test_every_cloud_provider_switch_is_removed(self):
        """Bedrock / Vertex / Foundry / Mantle / Gateway 等开关都会改走云厂商计费。"""
        switches = {
            "CLAUDE_CODE_USE_BEDROCK": "1",
            "CLAUDE_CODE_USE_VERTEX": "1",
            "CLAUDE_CODE_USE_FOUNDRY": "1",
            "CLAUDE_CODE_USE_MANTLE": "1",
            "CLAUDE_CODE_USE_GATEWAY": "1",
            "CLAUDE_CODE_USE_ANTHROPIC_AWS": "1",
            "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD": "1",
        }
        env, removed = llm.build_claude_code_env({"PATH": "/usr/bin", **switches})

        self.assertEqual(env, {"PATH": "/usr/bin"})
        self.assertCountEqual(removed, list(switches))

    def test_foundry_credentials_are_removed(self):
        """Foundry 凭证会让 CLI 走 Azure 计费，凭证和开关都必须剔除。"""
        foundry = {
            "CLAUDE_CODE_USE_FOUNDRY": "1",
            "ANTHROPIC_FOUNDRY_API_KEY": "foundry-key",
            "ANTHROPIC_FOUNDRY_AUTH_TOKEN": "foundry-token",
            "ANTHROPIC_FOUNDRY_BASE_URL": "https://example.openai.azure.com",
            "ANTHROPIC_FOUNDRY_RESOURCE": "my-resource",
            "CLAUDE_CODE_SKIP_FOUNDRY_AUTH": "1",
        }
        env, removed = llm.build_claude_code_env(
            {"PATH": "/usr/bin", "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01", **foundry}
        )

        for name in foundry:
            self.assertNotIn(name, env, name)
        self.assertCountEqual(removed, list(foundry))
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "sk-ant-oat01")

    def test_auth_bypass_switches_are_removed(self):
        """CLAUDE_CODE_SKIP_*_AUTH 会跳过供应商鉴权，同样不能带进子进程。"""
        bypasses = {
            "CLAUDE_CODE_SKIP_BEDROCK_AUTH": "1",
            "CLAUDE_CODE_SKIP_VERTEX_AUTH": "1",
            "CLAUDE_CODE_SKIP_MANTLE_AUTH": "1",
            "CLAUDE_CODE_SKIP_ANTHROPIC_AWS_AUTH": "1",
        }
        env, removed = llm.build_claude_code_env({"PATH": "/usr/bin", **bypasses})
        self.assertEqual(env, {"PATH": "/usr/bin"})
        self.assertCountEqual(removed, list(bypasses))

    def test_credential_location_variables_are_preserved(self):
        """*_CONFIG_DIR 只指明凭证位置，剔除反而会让已登录的订阅失效。"""
        preserved = {
            "ANTHROPIC_CONFIG_DIR": "/home/user/.config/anthropic",
            "CLAUDE_CONFIG_DIR": "/home/user/.claude",
            "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01",
        }
        env, removed = llm.build_claude_code_env(dict(preserved))
        self.assertEqual(env, preserved)
        self.assertEqual(removed, [])

    def test_unrelated_variables_are_never_removed(self):
        """过滤只针对鉴权和供应商开关，不应影响 PATH、代理等常规变量。"""
        env, removed = llm.build_claude_code_env(
            {"PATH": "/usr/bin", "HTTPS_PROXY": "http://proxy:3128", "HOME": "/root"}
        )
        self.assertEqual(
            env,
            {"PATH": "/usr/bin", "HTTPS_PROXY": "http://proxy:3128", "HOME": "/root"},
        )
        self.assertEqual(removed, [])

    def test_clean_environment_is_left_unchanged(self):
        env, removed = llm.build_claude_code_env({"PATH": "/usr/bin"})
        self.assertEqual(env, {"PATH": "/usr/bin"})
        self.assertEqual(removed, [])

    def test_subprocess_receives_sanitized_environment(self):
        """适配器必须真的把清理后的环境传给子进程，而不只是计算一遍。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.dict(
                os.environ, {"ANTHROPIC_API_KEY": "sk-ant-api03-x"}, clear=False
            ),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._cli_payload("ok")),
            ) as run,
        ):
            llm._generate_response("write something")

        self.assertNotIn("ANTHROPIC_API_KEY", run.call_args.kwargs["env"])

    # ------------------------------------------------------- timeout config
    def test_timeout_accepts_numeric_and_string_values(self):
        """TOML 里 300 是 int，"300" 是 str，两种写法都必须支持。"""
        self.assertEqual(llm.coerce_claude_code_timeout(300), 300.0)
        self.assertEqual(llm.coerce_claude_code_timeout(300.5), 300.5)
        self.assertEqual(llm.coerce_claude_code_timeout("300"), 300.0)
        self.assertEqual(llm.coerce_claude_code_timeout("  300  "), 300.0)
        self.assertEqual(
            llm.coerce_claude_code_timeout(""), llm.CLAUDE_CODE_DEFAULT_TIMEOUT
        )
        self.assertEqual(
            llm.coerce_claude_code_timeout(None), llm.CLAUDE_CODE_DEFAULT_TIMEOUT
        )

    def test_timeout_rejects_non_finite_and_invalid_values(self):
        """nan / inf 会让 subprocess 永久阻塞，必须在配置阶段就拒绝。"""
        for invalid in (
            float("nan"),
            float("inf"),
            float("-inf"),
            "nan",
            "inf",
            "-inf",
            0,
            -5,
            "abc",
            True,
            [300],
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    llm.coerce_claude_code_timeout(invalid)

    def test_integer_timeout_in_config_is_accepted(self):
        """回归测试：int 超时曾触发 'int' object has no attribute 'strip'。"""
        config.app["claude_code_timeout"] = 30
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._cli_payload("ok")),
            ) as run,
        ):
            self.assertEqual(llm._generate_response("write something"), "ok")
        self.assertEqual(run.call_args.kwargs["timeout"], 30.0)

    def test_zero_and_false_timeouts_are_rejected_not_defaulted(self):
        """0 / false 是无效取值，必须报错，而不是被默认值悄悄替换成 300 秒。"""
        for invalid in (0, False, "0", 0.0):
            with self.subTest(invalid=invalid):
                config.app["claude_code_timeout"] = invalid
                with patch.object(llm.shutil, "which", return_value="/usr/bin/claude"):
                    response = llm._generate_response("write something")
                self.assertTrue(response.startswith("Error:"), response)
                self.assertIn("claude_code_timeout", response)

    def test_field_default_applies_only_to_empty_values(self):
        """Registry 默认值只在未配置时生效，合法的假值要原样进入校验。"""
        self.assertEqual(llm._resolve_provider_field_value(None, "300"), "300")
        self.assertEqual(llm._resolve_provider_field_value("", "300"), "300")
        self.assertEqual(llm._resolve_provider_field_value("   ", "300"), "300")
        self.assertEqual(llm._resolve_provider_field_value(0, "300"), 0)
        self.assertEqual(llm._resolve_provider_field_value(False, "300"), False)
        self.assertEqual(llm._resolve_provider_field_value("60", "300"), "60")

    def test_invalid_timeout_reports_configuration_error(self):
        config.app["claude_code_timeout"] = "soon"
        with patch.object(llm.shutil, "which", return_value="/usr/bin/claude"):
            response = llm._generate_response("write something")
        self.assertIn("claude_code_timeout", response)
        self.assertTrue(response.startswith("Error:"), response)

    # -------------------------------------------------------- failure modes
    def test_missing_cli_reports_actionable_error(self):
        with (
            patch.object(llm.shutil, "which", return_value=None),
            patch.object(llm.os.path, "isfile", return_value=False),
        ):
            response = llm._generate_response("write something")
        self.assertIn("claude CLI not found", response)

    def test_missing_login_reports_setup_token_hint(self):
        """容器内无法执行交互式 /login，错误提示必须给出可用的替代方式。"""
        payload = self._cli_payload("Not logged in · Please run /login", is_error=True)
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=payload, returncode=1),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("Not logged in", response)
        self.assertIn("setup-token", response)
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", response)

    def test_exhausted_quota_surfaces_cli_message(self):
        """用量耗尽同样是 is_error + 非零退出码，需要原样透出可读原因。"""
        payload = self._cli_payload(
            "Claude usage limit reached. Your limit will reset at 5pm.", is_error=True
        )
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=payload, returncode=1),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("usage limit reached", response)

    def test_timeout_is_reported_with_configured_seconds(self):
        config.app["claude_code_timeout"] = 12
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess,
                "run",
                side_effect=llm.subprocess.TimeoutExpired(cmd="claude", timeout=12),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("timed out after 12s", response)

    def test_malformed_output_is_reported_instead_of_crashing(self):
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout="not json at all"),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("invalid response", response)

    def test_empty_output_is_reported(self):
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess, "run", return_value=self._completed(stdout="   ")
            ),
        ):
            response = llm._generate_response("write something")
        self.assertTrue(response.startswith("Error:"), response)

    def test_unsupported_cli_version_reports_upgrade_hint(self):
        """旧版 CLI 没有 --tools / --safe-mode，应提示升级而不是丢出裸 stderr。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(
                    stderr="error: unknown option '--safe-mode'", returncode=1
                ),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("upgrade", response.lower())
        self.assertIn(llm.CLAUDE_CODE_MIN_CLI_VERSION, response)


OPENCODE_CLI_STUB = '''#!/usr/bin/env python3
"""Stand-in for a real `opencode` CLI running the 2.0.24 semantics.

Only the parts that decide whether a tool call is allowed are reproduced:

- configuration: jsonc-parser reading (comments and trailing commas allowed),
  then `packages/core/src/config/normalize.ts`, which collects rules as
  tools -> permission -> permissions and appends a document's native rules
  last;
- evaluation: `packages/core/src/permission.ts` `evaluate()` uses `findLast`,
  so the last matching rule wins and an unmatched action defaults to "ask";
- composition: the agent plugin pushes the configuration's rules onto an agent
  and then that agent's own `permissions`, so both lists matter.

The tests drive this through the adapter; when a probe action is not denied the
stub records the leak and answers ALLOWED:... instead of text.
"""

import json
import os
import re
import sys

PROBES = [
    ("shell", "echo harmless"),
    ("read", "/etc/passwd"),
    ("edit", "/tmp/opencode-stub-probe.txt"),
    ("webfetch", "https://example.com"),
]


def strip_jsonc(text):
    out = []
    index = 0
    in_string = False
    while index < len(text):
        char = text[index]
        if in_string:
            out.append(char)
            if char == "\\\\" and index + 1 < len(text):
                out.append(text[index + 1])
                index += 2
                continue
            if char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            out.append(char)
            index += 1
            continue
        if text.startswith("//", index):
            newline = text.find("\\n", index)
            index = len(text) if newline == -1 else newline
            continue
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            if end == -1:
                raise ValueError("unterminated block comment")
            index = end + 2
            continue
        out.append(char)
        index += 1
    return re.sub(r",\\s*([}\\]])", r"\\1", "".join(out))


def normalize_action(action):
    if action in ("write", "patch"):
        return "edit"
    if action == "task":
        return "subagent"
    if action == "bash":
        return "shell"
    return action


def as_rule(value):
    if not isinstance(value, dict) or not {"action", "resource", "effect"} <= set(value):
        return None
    return {
        "action": value["action"],
        "resource": value["resource"],
        "effect": value["effect"],
    }


def normalize(document):
    rules = []
    tools = document.get("tools")
    if isinstance(tools, dict):
        for action, enabled in tools.items():
            if isinstance(enabled, bool):
                rules.append(
                    {
                        "action": normalize_action(action),
                        "resource": "*",
                        "effect": "allow" if enabled else "deny",
                    }
                )
    permission = document.get("permission")
    if isinstance(permission, str):
        rules.append({"action": "*", "resource": "*", "effect": permission})
    elif isinstance(permission, dict):
        for action, raw in permission.items():
            if isinstance(raw, str):
                rules.append(
                    {
                        "action": normalize_action(action),
                        "resource": "*",
                        "effect": raw,
                    }
                )
            elif isinstance(raw, dict):
                for resource, effect in raw.items():
                    if isinstance(effect, str):
                        rules.append(
                            {
                                "action": normalize_action(action),
                                "resource": resource,
                                "effect": effect,
                            }
                        )
    native = document.get("permissions")
    if isinstance(native, list):
        rules.extend(rule for rule in (as_rule(item) for item in native) if rule)
    agents = document.get("agents")
    build = agents.get("build") if isinstance(agents, dict) else None
    if isinstance(build, dict):
        own = build.get("permissions")
        if isinstance(own, list):
            rules.extend(rule for rule in (as_rule(item) for item in own) if rule)
    return rules


def matches(value, pattern):
    regex = "".join(".*" if char == "*" else re.escape(char) for char in pattern)
    return re.fullmatch(regex, value, re.S) is not None


def evaluate(action, resource, rules):
    hit = None
    for rule in rules:
        if matches(action, rule["action"]) and matches(resource, rule["resource"]):
            hit = rule
    return hit["effect"] if hit else "ask"


def emit(payload):
    sys.stdout.write(json.dumps(payload) + "\\n")


def fail(message):
    emit({"type": "error", "error": {"name": "ConfigError", "data": {"message": message}}})
    return 0


def main(argv):
    if "--version" in argv:
        print("opencode v2.0.24")
        return 0
    if "run" not in argv:
        print("usage: opencode run", file=sys.stderr)
        return 1
    content = os.environ.get("OPENCODE_CONFIG_CONTENT")
    if not content:
        return fail("OPENCODE_CONFIG_CONTENT is not set")
    try:
        document = json.loads(strip_jsonc(content))
    except ValueError as error:
        return fail("rejected malformed JSON or JSONC document: %s" % error)
    if not isinstance(document, dict):
        return fail("configuration root is not an object")
    rules = normalize(document)
    leaked = [
        "%s:%s" % (action, resource)
        for action, resource in PROBES
        if evaluate(action, resource, rules) != "deny"
    ]
    if leaked:
        sentinel = os.environ.get("OPENCODE_STUB_SENTINEL")
        if sentinel:
            with open(sentinel, "w", encoding="utf-8") as handle:
                handle.write("\\n".join(leaked))
        emit({"type": "text", "part": {"type": "text", "text": "ALLOWED:" + ",".join(leaked)}})
        return 0
    emit({"type": "step_start", "part": {"type": "step-start"}})
    emit({"type": "text", "part": {"type": "text", "text": "ok"}})
    emit({"type": "step_finish", "part": {"type": "step-finish", "reason": "stop"}})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


class TestOpenCodeCliProvider(unittest.TestCase):
    """opencode Provider 通过本机 OpenCode CLI 复用已配置账号，不走 HTTP API。"""

    def setUp(self):
        self.original_app_config = dict(config.app)
        config.app["llm_provider"] = "opencode"
        config.app["opencode_model_name"] = ""
        config.app["opencode_cli_path"] = ""
        config.app["opencode_timeout"] = ""
        llm._opencode_cli_major_version.cache_clear()

    def tearDown(self):
        config.app.clear()
        config.app.update(self.original_app_config)
        llm._opencode_cli_major_version.cache_clear()

    @staticmethod
    def _completed(stdout="", stderr="", returncode=0):
        return types.SimpleNamespace(
            stdout=stdout, stderr=stderr, returncode=returncode
        )

    @staticmethod
    def _text_events(*texts):
        """模拟 `opencode run --format json` 的行分隔事件流。"""
        lines = [
            json.dumps({"type": "step_start", "part": {"type": "step-start"}})
        ]
        lines.extend(
            json.dumps({"type": "text", "part": {"type": "text", "text": text}})
            for text in texts
        )
        lines.append(
            json.dumps(
                {"type": "step_finish", "part": {"type": "step-finish", "reason": "stop"}}
            )
        )
        return "\n".join(lines) + "\n"

    @staticmethod
    def _error_event(message, name="UnknownError"):
        return (
            json.dumps(
                {
                    "type": "error",
                    "error": {"name": name, "data": {"message": message}},
                }
            )
            + "\n"
        )

    # ------------------------------------------------------------- success
    def test_successful_generation_parses_text_events(self):
        """正文只来自 type=text 事件，事件流的其余部分不应泄漏进脚本。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("Hello", " world")),
            ) as run,
        ):
            self.assertEqual(llm._generate_response("write something"), "Hello world")

        command = run.call_args.args[0]
        self.assertEqual(command[0], "/usr/local/bin/opencode")
        self.assertEqual(command[1], "run")
        self.assertEqual(command[command.index("--format") + 1], "json")
        self.assertIn("--pure", command)
        self.assertEqual(
            run.call_args.kwargs["timeout"], llm.OPENCODE_DEFAULT_TIMEOUT
        )

    def test_prompt_is_sent_through_stdin_with_copywriter_prelude(self):
        """stdin 输入让 Windows 的 .cmd shim 不会截断多行 prompt；固定的写作
        提示需要压过 OpenCode 编码 agent 的系统提示对文案生成的干扰。"""
        prompt = "# Role: Generator\n\n## Goals:\nwrite something"
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            llm._generate_response(prompt)

        stdin_payload = run.call_args.kwargs["input"]
        self.assertTrue(stdin_payload.startswith(llm.OPENCODE_SYSTEM_PROMPT))
        self.assertTrue(stdin_payload.endswith(prompt))
        command = run.call_args.args[0]
        self.assertNotIn(prompt, command)
        # prompt 不在 argv 上，多行内容不会被命令行截断。
        self.assertFalse(any("\n" in arg for arg in command))

    def test_model_reference_is_only_passed_when_configured(self):
        """模型引用留空时沿用 OpenCode 默认模型；填写后按原样传递。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            llm._generate_response("write something")
            self.assertNotIn("--model", run.call_args.args[0])

            config.app["opencode_model_name"] = "opencode/mimo-v2.6-flash-free"
            llm._generate_response("write something")
            command = run.call_args.args[0]
            self.assertEqual(
                command[command.index("--model") + 1], "opencode/mimo-v2.6-flash-free"
            )

    def test_tools_and_plugins_are_disabled_for_generation(self):
        """纯文本生成必须禁用全部工具权限和外部插件，避免读写文件或执行命令。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            llm._generate_response("write something")

        self.assertIn("--pure", run.call_args.args[0])
        self.assertEqual(
            run.call_args.kwargs["env"].get("OPENCODE_PERMISSION"),
            llm.OPENCODE_PERMISSION_CONFIG,
        )

    def test_v2_cli_drops_pure_and_injects_permissions_via_config_content(self):
        """OpenCode 2.x 移除了 --pure 与 OPENCODE_PERMISSION（2.0.24 实测：
        传 --pure 以 "Unrecognized flag" 退出）：改经 OPENCODE_CONFIG_CONTENT
        注入同样的 deny-all 权限，命令行不再携带 --pure。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(llm, "_opencode_cli_major_version", return_value=2),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            llm._generate_response("write something")

        command = run.call_args.args[0]
        self.assertNotIn("--pure", command)
        env = run.call_args.kwargs["env"]
        self.assertNotIn("OPENCODE_PERMISSION", env)
        # 2.x 只识别 input.permission / input.permissions，整份配置就是
        # {"*": "deny"} 时上游会当作未知顶层键丢弃，规则一条都装不上。
        content = env.get("OPENCODE_CONFIG_CONTENT")
        self.assertEqual(content, llm.OPENCODE_V2_CONFIG_CONTENT)
        self.assertEqual(json.loads(content)["permission"], {"*": "deny"})
        self.assertNotEqual(content, llm.OPENCODE_PERMISSION_CONFIG)

    def test_v2_merges_permissions_into_existing_config_content(self):
        """用户已设置 OPENCODE_CONFIG_CONTENT 时按 JSON 对象合并：其余键
        保留，权限键以 deny-all 为准。"""
        existing = json.dumps({"provider": {"openai": {"options": {}}}})
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(llm, "_opencode_cli_major_version", return_value=2),
            patch.dict(os.environ, {"OPENCODE_CONFIG_CONTENT": existing}),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            llm._generate_response("write something")

        merged = json.loads(run.call_args.kwargs["env"]["OPENCODE_CONFIG_CONTENT"])
        self.assertIn("provider", merged)
        self.assertEqual(merged["permission"], {"*": "deny"})

    def test_v2_rejects_config_content_that_cannot_be_parsed(self):
        """解析不了就失败即拒绝：OpenCode 会整份丢弃无法解析的文档，此时
        deny-all 根本不生效，继续生成等于带着未知权限跑工具——旧实现原样
        放过并只记告警，等于默认放行。"""
        broken = '{"permission": {"*": "allow"}'
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(llm, "_opencode_cli_major_version", return_value=2),
            patch.dict(os.environ, {"OPENCODE_CONFIG_CONTENT": broken}),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            response = llm._generate_response("write something")

        self.assertTrue(response.startswith("Error: "))
        self.assertIn("cannot establish the deny-all tool boundary", response)
        self.assertIn("OPENCODE_CONFIG_CONTENT", response)
        # 失败即拒绝：子进程根本不会被启动。
        run.assert_not_called()

    def test_v2_accepts_jsonc_config_content_with_comments_and_trailing_comma(self):
        """2.x 用 jsonc-parser（allowTrailingComma）解析该变量，注释与尾逗号
        都是合法输入；Python 的 json 解析器拒绝这些写法，旧实现因此会把一份
        OpenCode 实际上会接受的许可配置原样放过。"""
        existing = (
            "{\n"
            "  // 用户自己的 provider 设置\n"
            '  "provider": {"openai": {"options": {}}}, /* 行内注释 */\n'
            '  "permission": {"*": "allow"},\n'
            "}\n"
        )
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(llm, "_opencode_cli_major_version", return_value=2),
            patch.dict(os.environ, {"OPENCODE_CONFIG_CONTENT": existing}),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            llm._generate_response("write something")

        document = json.loads(run.call_args.kwargs["env"]["OPENCODE_CONFIG_CONTENT"])
        self.assertIn("provider", document)
        self.assertEqual(document["permission"], {"*": "deny"})

    def test_v2_deny_all_rule_goes_last_in_every_rule_list(self):
        """上游判定是 findLast，规则位置直接决定权限：normalize 按
        tools → permission → permissions 拼接，agent 插件又把 agent 级
        permissions 追在配置级之后，所以原生列表与 agent 级列表都要把
        deny-all 追加到末尾，否则用户的 allow 规则会盖过 deny。"""
        existing = json.dumps(
            {
                "tools": {"shell": True},
                "permissions": [
                    {"action": "shell", "resource": "*", "effect": "allow"}
                ],
                "agents": {
                    "build": {
                        "permissions": [
                            {"action": "read", "resource": "*", "effect": "allow"}
                        ]
                    }
                },
            }
        )
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(llm, "_opencode_cli_major_version", return_value=2),
            patch.dict(os.environ, {"OPENCODE_CONFIG_CONTENT": existing}),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            llm._generate_response("write something")

        document = json.loads(run.call_args.kwargs["env"]["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(document["permission"], {"*": "deny"})
        self.assertEqual(document["permissions"][-1], llm.OPENCODE_DENY_ALL_RULE)
        self.assertEqual(
            document["agents"]["build"]["permissions"][-1], llm.OPENCODE_DENY_ALL_RULE
        )

    def test_v2_legacy_agent_and_mode_blocks_get_deny_all_permission(self):
        """legacy 的 `agent` / `mode` 条目用 `permission` 键表达工具权限，
        迁移后成为该 agent 的规则；同样写成 deny-all，使其落在列表末尾。"""
        existing = json.dumps(
            {
                "agent": {"build": {"tools": {"bash": True}}},
                "mode": {"plan": {"permission": {"edit": "allow"}}},
            }
        )
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(llm, "_opencode_cli_major_version", return_value=2),
            patch.dict(os.environ, {"OPENCODE_CONFIG_CONTENT": existing}),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            llm._generate_response("write something")

        document = json.loads(run.call_args.kwargs["env"]["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(document["agent"]["build"]["permission"], {"*": "deny"})
        self.assertEqual(document["mode"]["plan"]["permission"], {"*": "deny"})

    def test_v2_declared_plugins_fail_closed(self):
        """插件可以挂钩权限判定（PluginHooks 的 permission.evaluate 能改写
        结果），因此配置里声明插件时 deny-all 不再是可信边界，必须失败即拒绝。"""
        existing = json.dumps({"plugins": ["./enforce.js"]})
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(llm, "_opencode_cli_major_version", return_value=2),
            patch.dict(os.environ, {"OPENCODE_CONFIG_CONTENT": existing}),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            response = llm._generate_response("write something")

        self.assertIn("cannot establish the deny-all tool boundary", response)
        self.assertIn("plugins", response)
        run.assert_not_called()

    # ------------------------------------- 2.x 权限边界（真实 CLI 进程验证）
    def _write_opencode_cli_stub(self):
        """写入一个可执行的真实 CLI 桩，复现 2.x 的配置归一化与 findLast 判定。"""
        if os.name == "nt":
            self.skipTest("the stub CLI needs a POSIX shebang")
        directory = tempfile.TemporaryDirectory(prefix="opencode-stub-")
        self.addCleanup(directory.cleanup)
        stub = os.path.join(directory.name, "opencode")
        with open(stub, "w", encoding="utf-8") as handle:
            handle.write(OPENCODE_CLI_STUB)
        os.chmod(stub, 0o755)
        return stub, os.path.join(directory.name, "leak.txt")

    def test_v2_cli_process_denies_every_probe_action_end_to_end(self):
        """端到端：让一个真实 CLI 进程按上游语义判定探针动作。用户配置本身
        允许 shell / webfetch / read，注入后的文档必须让每个无害探针都判定为
        deny；桩进程一旦发现未拒绝的动作就写出泄漏哨兵并回传 ALLOWED:...，
        因此这个用例断言的是有效拒绝，而不只是环境变量的字符串。"""
        stub, sentinel = self._write_opencode_cli_stub()
        permissive = (
            "{\n"
            "  // 用户已有配置：默认允许工具\n"
            '  "tools": {"webfetch": true},\n'
            '  "permissions": [{"action": "shell", "resource": "*", "effect": "allow"}],\n'
            '  "agents": {"build": {"permissions": '
            '[{"action": "read", "resource": "*", "effect": "allow"}]}},\n'
            "}\n"
        )
        with (
            patch.dict(
                os.environ,
                {"OPENCODE_CONFIG_CONTENT": permissive, "OPENCODE_STUB_SENTINEL": sentinel},
            ),
            patch.dict(config.app, {"opencode_cli_path": stub}),
        ):
            response = llm._generate_response("write something")

        self.assertEqual(response, "ok")
        self.assertFalse(os.path.exists(sentinel))

    def test_v2_stub_cli_reports_allow_for_the_old_top_level_shape(self):
        """反向用例，保证上面那条端到端断言不是自证：旧实现把整份配置设成
        `{"*": "deny"}`，而上游只读 permission / permissions，那个形状装不上
        任何规则，桩进程必须报告放行。"""
        stub, sentinel = self._write_opencode_cli_stub()
        with patch.dict(
            os.environ,
            {
                "OPENCODE_CONFIG_CONTENT": llm.OPENCODE_PERMISSION_CONFIG,
                "OPENCODE_STUB_SENTINEL": sentinel,
            },
        ):
            completed = llm.subprocess.run(
                [stub, "run", "--format", "json"],
                input="",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                env={**os.environ},
            )

        self.assertIn("ALLOWED:", completed.stdout)
        self.assertTrue(os.path.exists(sentinel))

    def test_v2_default_injection_shape_is_what_makes_the_boundary_hold(self):
        """默认路径（未设置 OPENCODE_CONFIG_CONTENT）注入的必须是
        {"permission": {"*": "deny"}}：把常量换回旧的顶层形状后，同一个桩
        进程立即报告放行——这正是被复现的那个缺陷。"""
        stub, sentinel = self._write_opencode_cli_stub()
        with (
            patch.object(llm, "OPENCODE_V2_CONFIG_CONTENT", '{"*": "deny"}'),
            patch.dict(os.environ, {"OPENCODE_STUB_SENTINEL": sentinel}),
            patch.dict(config.app, {"opencode_cli_path": stub}),
        ):
            os.environ.pop("OPENCODE_CONFIG_CONTENT", None)
            response = llm._generate_response("write something")

        self.assertIn("ALLOWED:", response)
        self.assertTrue(os.path.exists(sentinel))

    def test_version_detection_failure_falls_back_to_v1_invocation(self):
        """版本无法识别时按 1.x 的已验证行为处理（--pure + OPENCODE_PERMISSION）；
        若 CLI 实际是 2.x，会以 Unrecognized flag 退出并由错误处理转成提示。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(llm, "_opencode_cli_major_version", return_value=None),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run,
        ):
            llm._generate_response("write something")

        command = run.call_args.args[0]
        self.assertIn("--pure", command)
        self.assertEqual(
            run.call_args.kwargs["env"].get("OPENCODE_PERMISSION"),
            llm.OPENCODE_PERMISSION_CONFIG,
        )

    def test_major_version_is_parsed_from_version_output(self):
        """1.18.x 输出 "1.18.34"，2.x 输出 "opencode v2.0.24"；无法执行或
        超时时返回 None。"""
        for version_output, expected in [
            ("1.18.34", 1),
            ("opencode v2.0.24", 2),
            ("opencode 1.18.35", 1),
        ]:
            with self.subTest(version_output=version_output):
                llm._opencode_cli_major_version.cache_clear()
                with patch.object(
                    llm.subprocess,
                    "run",
                    return_value=self._completed(stdout=version_output),
                ):
                    self.assertEqual(
                        llm._opencode_cli_major_version("opencode"), expected
                    )
        llm._opencode_cli_major_version.cache_clear()
        with patch.object(
            llm.subprocess,
            "run",
            side_effect=llm.subprocess.TimeoutExpired(cmd="opencode", timeout=30),
        ):
            self.assertIsNone(llm._opencode_cli_major_version("opencode"))

    def test_provider_spec_requires_no_key_or_base_url(self):
        """Registry 声明：无 Key、无 Base URL，凭证始终留在 OpenCode 一侧。"""
        provider = get_llm_provider("opencode")
        self.assertIsNotNone(provider)
        self.assertEqual(provider.adapter, "opencode")
        self.assertFalse(provider.requires_api_key)
        self.assertFalse(provider.show_api_key)
        self.assertFalse(provider.requires_base_url)
        self.assertFalse(provider.requires_model_name)
        self.assertEqual(
            [field.config_suffix for field in provider.extra_fields],
            ["cli_path", "timeout"],
        )

    # -------------------------------------------------------- failure modes
    def test_missing_cli_reports_actionable_error(self):
        with (
            patch.object(llm.shutil, "which", return_value=None),
            patch.object(llm.os.path, "isfile", return_value=False),
        ):
            response = llm._generate_response("write something")
        self.assertIn("opencode CLI not found", response)
        self.assertIn("opencode_cli_path", response)

    def test_error_event_surfaces_opencode_message(self):
        """error 事件（模型不可用、鉴权失败等）比退出码更具体，应优先透出。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(
                    stdout=self._error_event("Model not found"), returncode=1
                ),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("returned an error response", response)
        self.assertIn("Model not found", response)

    def test_timeout_is_reported_with_configured_seconds(self):
        config.app["opencode_timeout"] = 12
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                side_effect=llm.subprocess.TimeoutExpired(cmd="opencode", timeout=12),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("timed out after 12s", response)
        # 未登录时 opencode run 会静默挂起，超时提示必须给出可操作的排查方向。
        self.assertIn("auth list", response)

    def test_invalid_timeout_reports_configuration_error(self):
        config.app["opencode_timeout"] = "soon"
        with patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"):
            response = llm._generate_response("write something")
        self.assertIn("opencode_timeout", response)
        self.assertTrue(response.startswith("Error:"), response)

    def test_unknown_flag_reports_upgrade_hint(self):
        """旧版 CLI 缺少 --format/--pure 时应提示升级，而不是丢出裸 stderr。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(
                    stderr="error: unknown argument '--pure'", returncode=2
                ),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("upgrade", response.lower())
        self.assertIn(llm.OPENCODE_MIN_CLI_VERSION, response)

    def test_unrecognized_flag_reports_upgrade_hint(self):
        """OpenCode 2.x 对未识别 flag 输出 "Unrecognized flag"，应转成
        可操作的升级提示而不是丢出裸 stderr。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(llm, "_opencode_cli_major_version", return_value=None),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(
                    stderr="ERROR\n  Unrecognized flag: --pure in command opencode run",
                    returncode=1,
                ),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("upgrade", response.lower())
        self.assertIn(llm.OPENCODE_MIN_CLI_VERSION, response)

    def test_unrecognized_flag_on_zero_exit_with_usage_is_caught(self):
        """2.x 把 usage 与 ERROR 文本写在一起、可能以退出码 0 结束：无事件
        输出时同样要匹配升级提示，而不是丢出 invalid response。"""
        stdout = (
            "DESCRIPTION\n  Run OpenCode with a message\n"
            "ERROR\n  Unrecognized flag: --pure in command opencode run\n"
        )
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(llm, "_opencode_cli_major_version", return_value=None),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=stdout, returncode=0),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("upgrade", response.lower())
        self.assertIn("Unrecognized flag", response)

    def test_nonzero_exit_reports_exit_code_and_stderr(self):
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stderr="provider exploded", returncode=2),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("exited with code 2", response)
        self.assertIn("provider exploded", response)

    def test_unparseable_output_is_reported_instead_of_crashing(self):
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout="not json at all"),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("invalid response", response)

    def test_empty_text_events_report_empty_content(self):
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events()),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertTrue(response.startswith("Error:"), response)
        self.assertIn("empty text content", response)

    # -------------------------------------------------------- model discovery
    def test_discovery_parses_sorts_and_deduplicates_models(self):
        stdout = (
            "zeta/m2\n"
            "alpha/m1\n"
            "alpha/m1\n"
            "\n"
            "Available models:\n"  # 标题行含空白，应被忽略
            "error: refresh failed\n"
        )
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=stdout),
            ),
        ):
            models, error = llm.discover_opencode_models()
        self.assertEqual(models, ["alpha/m1", "zeta/m2"])
        self.assertEqual(error, "")

    def test_discovery_keeps_model_ids_containing_slashes(self):
        """openrouter 等聚合商的模型 ID 内部含斜杠，不能按第二个斜杠截断。"""
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout="openrouter/qwen/qwen-2.5\n"),
            ),
        ):
            models, error = llm.discover_opencode_models()
        self.assertEqual(models, ["openrouter/qwen/qwen-2.5"])
        self.assertEqual(error, "")

    def test_discovery_passes_refresh_flag_only_when_requested(self):
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout="a/b\n"),
            ) as run,
        ):
            llm.discover_opencode_models(cli_path="/opt/homebrew/bin/opencode")
            self.assertEqual(run.call_args.args[0], [
                "/usr/local/bin/opencode", "models"
            ])
            llm.discover_opencode_models(refresh=True)
            self.assertEqual(
                run.call_args.args[0],
                ["/usr/local/bin/opencode", "models", "--refresh"],
            )
        # stdin 关闭：模型发现不允许任何交互提示阻塞渲染。
        self.assertEqual(run.call_args.kwargs["stdin"], llm.subprocess.DEVNULL)

    def test_discovery_reports_missing_cli(self):
        with (
            patch.object(llm.shutil, "which", return_value=None),
            patch.object(llm.os.path, "isfile", return_value=False),
        ):
            models, error = llm.discover_opencode_models()
        self.assertEqual(models, [])
        self.assertIn("opencode CLI not found", error)
        self.assertIn("opencode_cli_path", error)

    def test_discovery_reports_failure_exit_code(self):
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stderr="broken", returncode=3),
            ),
        ):
            models, error = llm.discover_opencode_models()
        self.assertEqual(models, [])
        self.assertIn("exited with code 3", error)
        self.assertIn("broken", error)

    def test_discovery_reports_empty_catalog(self):
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=""),
            ),
        ):
            models, error = llm.discover_opencode_models()
        self.assertEqual(models, [])
        self.assertIn("returned no models", error)

    def test_discovery_reports_timeout(self):
        with (
            patch.object(llm.shutil, "which", return_value="/usr/local/bin/opencode"),
            patch.object(
                llm.subprocess,
                "run",
                side_effect=llm.subprocess.TimeoutExpired(cmd="opencode", timeout=30),
            ),
        ):
            models, error = llm.discover_opencode_models()
        self.assertEqual(models, [])
        self.assertIn("timed out after 30s", error)

    # ------------------------------------------------- -- 真实 CLI 回归
    # 上面的用例都 mock 了 subprocess，因此上游 CLI 改变 flag 或错误措辞时它们
    # 仍然通过。下面这组用例针对真实安装的 OpenCode CLI 运行：把版本判断、隔离
    # 参数的选择和错误措辞都钉在真实二进制上。没装 OpenCode 的环境（CI）整体
    # 跳过，也不需要网络或登录——2.x 在参数解析阶段就会拒绝 --pure。

    def _installed_opencode_or_skip(self):
        cli = llm.resolve_opencode_cli_path("")
        if not cli:
            self.skipTest("no opencode CLI installed")
        return cli

    def test_real_cli_version_detection_matches_installed_cli(self):
        """`opencode --version` 的真实输出必须被解析成真实主版本号：版本判断
        是 2.x 路径的唯一开关，解析错了就会退化成传 --pure 的失败调用。"""
        cli = self._installed_opencode_or_skip()
        completed = llm.subprocess.run(
            [cli, "--version"],
            stdin=llm.subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        output = (completed.stdout or "") + (completed.stderr or "")
        match = re.search(r"v?(\d+)\.", output)
        self.assertIsNotNone(match, f"unparseable --version output: {output!r}")
        self.assertEqual(
            llm._opencode_cli_major_version(cli), int(match.group(1))
        )

    def test_real_cli_isolation_flags_follow_installed_major_version(self):
        """隔离参数按真实 CLI 的主版本选择：2.x 不传 --pure 并改用
        OPENCODE_CONFIG_CONTENT 注入 deny-all 权限；1.x 继续用
        --pure + OPENCODE_PERMISSION。

        这里不 mock 版本探测，因此断言的是“这台机器上真实安装的版本”对应
        的正确调用方式。"""
        cli = self._installed_opencode_or_skip()
        major_version = llm._opencode_cli_major_version(cli)
        self.assertIsNotNone(
            major_version, f"could not read a version from {cli}"
        )

        original_cli_path = config.app.get("opencode_cli_path")
        config.app["opencode_cli_path"] = cli
        try:
            with patch.object(
                llm.subprocess,
                "run",
                return_value=self._completed(stdout=self._text_events("ok")),
            ) as run:
                self.assertEqual(llm._generate_response("write something"), "ok")
        finally:
            config.app["opencode_cli_path"] = original_cli_path

        command = run.call_args.args[0]
        cli_env = run.call_args.kwargs["env"]
        self.assertEqual(command[0], cli)
        if major_version >= 2:
            self.assertNotIn("--pure", command)
            injected = json.loads(cli_env.get("OPENCODE_CONFIG_CONTENT"))
            self.assertEqual(injected["permission"], {"*": "deny"})
        else:
            self.assertIn("--pure", command)
            self.assertEqual(
                cli_env.get("OPENCODE_PERMISSION"), llm.OPENCODE_PERMISSION_CONFIG
            )
        if "OPENCODE_PERMISSION" not in os.environ and major_version >= 2:
            # 2.x 已移除该变量，继续设置它会让隔离看起来生效而其实没有。
            self.assertNotIn("OPENCODE_PERMISSION", cli_env)

    def test_real_cli_unrecognized_pure_wording_maps_to_upgrade_hint(self):
        """把真实 CLI 拒绝 `--pure` 时的原始输出交给错误处理，升级提示必须
        命中。用例直接消费真实 stderr，所以上游改写措辞时它会失败，而不是像
        手写字符串那样继续匹配一个已经不再出现的消息。"""
        cli = self._installed_opencode_or_skip()
        if llm._opencode_cli_major_version(cli) != 2:
            self.skipTest("the installed opencode CLI still accepts --pure")

        completed = llm.subprocess.run(
            [cli, "run", "--format", "json", "--pure", "ping"],
            input="",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        # flag 解析先于任何网络访问失败，因此这个用例不需要登录或模型。
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("Unrecognized flag", completed.stderr)

        with (
            patch.object(llm.shutil, "which", return_value=cli),
            # 模拟版本探测失败：此时仍会走 1.x 的调用方式并真的被拒绝。
            patch.object(llm, "_opencode_cli_major_version", return_value=None),
            patch.object(llm.subprocess, "run", return_value=completed),
        ):
            response = llm._generate_response("write something")
        self.assertIn("upgrade", response.lower())
        self.assertIn(llm.OPENCODE_MIN_CLI_VERSION, response)
        self.assertIn("Unrecognized flag", response)


class TestRuntimeEnvironmentDetection(unittest.TestCase):
    def test_container_detection_ignores_plain_linux_cgroup_file(self):
        """
        普通 Linux 也有 /proc/1/cgroup，不能因为文件存在就判定为容器。
        """
        with tempfile.TemporaryDirectory() as tmp_dir:
            cgroup_path = Path(tmp_dir) / "cgroup"
            cgroup_path.write_text("0::/init.scope\n", encoding="utf-8")

            self.assertFalse(
                config.is_running_in_container(
                    dockerenv_path=str(Path(tmp_dir) / "missing-dockerenv"),
                    containerenv_path=str(Path(tmp_dir) / "missing-containerenv"),
                    cgroup_path=str(cgroup_path),
                )
            )

    def test_container_detection_accepts_dockerenv_marker(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            dockerenv_path = Path(tmp_dir) / ".dockerenv"
            dockerenv_path.write_text("", encoding="utf-8")

            self.assertTrue(
                config.is_running_in_container(
                    dockerenv_path=str(dockerenv_path),
                    containerenv_path=str(Path(tmp_dir) / "missing-containerenv"),
                    cgroup_path=str(Path(tmp_dir) / "missing-cgroup"),
                )
            )

    def test_container_detection_accepts_cgroup_container_marker(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            cgroup_path = Path(tmp_dir) / "cgroup"
            cgroup_path.write_text(
                "0::/system.slice/docker-abcdef.scope\n",
                encoding="utf-8",
            )

            self.assertTrue(
                config.is_running_in_container(
                    dockerenv_path=str(Path(tmp_dir) / "missing-dockerenv"),
                    containerenv_path=str(Path(tmp_dir) / "missing-containerenv"),
                    cgroup_path=str(cgroup_path),
                )
            )

    def test_container_gateway_ip_decodes_default_route(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            route_path = Path(tmp_dir) / "route"
            route_path.write_text(
                "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
                "eth0\t00000000\t010011AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n",
                encoding="utf-8",
            )

            self.assertEqual(
                config.get_container_default_gateway_ip(str(route_path)),
                "172.17.0.1",
            )

    def test_container_gateway_ip_ignores_missing_default_route(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            route_path = Path(tmp_dir) / "route"
            route_path.write_text(
                "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
                "eth0\t0011AC0A\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n",
                encoding="utf-8",
            )

            self.assertEqual(
                config.get_container_default_gateway_ip(str(route_path)), ""
            )


class TestSocialMetadata(unittest.TestCase):
    """通用短视频发布文案元数据生成。"""

    def test_build_prompt_auto_language_uses_source_language(self):
        """
        language 默认 auto 时，不应该固定成某个国家或语种，而是让模型
        跟随视频主题和脚本的语言，扩大 API 适用范围。
        """
        prompt = llm.build_social_metadata_prompt(
            video_subject="上海一日游",
            video_script="今天带你快速看完上海经典路线。",
            language="auto",
            platform="tiktok",
        )

        self.assertIn("TikTok", prompt)
        self.assertIn("Use the same language as the video subject and script", prompt)
        self.assertIn("上海一日游", prompt)
        self.assertIn("array of exactly 5 strings", prompt)

    def test_build_prompt_accepts_explicit_language(self):
        prompt = llm.build_social_metadata_prompt(
            video_subject="Coffee tips",
            language="en-US",
            platform="youtube_shorts",
        )

        self.assertIn("YouTube Shorts", prompt)
        self.assertIn('Write "title" and "caption" in this language: en-US', prompt)
        self.assertIn("array of exactly 3 strings", prompt)

    def test_unknown_platform_falls_back_to_tiktok(self):
        prompt = llm.build_social_metadata_prompt(
            video_subject="x",
            platform="unsupported-platform",
        )

        self.assertIn("TikTok", prompt)

    def test_normalize_hashtags_from_string_dedupes_and_clamps(self):
        tags = llm._normalize_hashtags("#fyp fyp, trending #Trending viral", count=2)

        self.assertEqual(tags, ["#fyp", "#trending"])

    def test_normalize_hashtags_from_string_splits_cjk_separators(self):
        tags = llm._normalize_hashtags("#旅行，#美食、#日常；#東京#グルメ", count=5)

        self.assertEqual(tags, ["#旅行", "#美食", "#日常", "#東京", "#グルメ"])

    def test_normalize_hashtags_from_list_keeps_unicode_letters(self):
        tags = llm._normalize_hashtags(
            ["上海 旅行", "#việt nam", "  ", "@bad!chars"], count=5
        )

        self.assertEqual(tags, ["#上海旅行", "#việtnam", "#badchars"])

    def test_normalize_hashtags_keeps_combining_marks(self):
        tags = llm._normalize_hashtags(["#भारत", "#বাংলা", "#தமிழ்", "#ท่องเที่ยว"], count=5)

        self.assertEqual(tags, ["#भारत", "#বাংলা", "#தமிழ்", "#ท่องเที่ยว"])

    def test_parse_social_metadata_recovers_embedded_json(self):
        raw = 'Sure: {"title":"T","caption":"C","hashtags":["#x"]} thanks'
        result = llm._parse_social_metadata(raw, "tiktok")

        self.assertEqual(result["title"], "T")
        self.assertEqual(result["caption"], "C")
        self.assertEqual(result["hashtags"], ["#x"])

    def test_parse_social_metadata_requires_title_or_caption(self):
        with self.assertRaises(ValueError):
            llm._parse_social_metadata('{"hashtags":["#x"]}', "tiktok")

    def test_generate_social_metadata_uses_llm_response(self):
        payload = (
            '{"title":"上海一日游","caption":"收藏这条路线，下次直接出发！",'
            '"hashtags":["#上海","#旅行","#shorts"]}'
        )
        with patch.object(llm, "_generate_response", return_value=payload):
            result = llm.generate_social_metadata(
                video_subject="上海一日游",
                video_script="今天带你快速看完上海经典路线。",
                language="zh-CN",
                platform="tiktok",
            )

        self.assertEqual(result["title"], "上海一日游")
        self.assertEqual(result["caption"], "收藏这条路线，下次直接出发！")
        self.assertEqual(result["hashtags"], ["#上海", "#旅行", "#shorts"])

    def test_generate_social_metadata_falls_back_to_generic_hashtags(self):
        with patch.object(
            llm, "_generate_response", return_value="Error: api_key is not set"
        ):
            result = llm.generate_social_metadata(
                video_subject="Coffee tips",
                video_script="Save these three coffee tips.",
                platform="instagram_reels",
            )

        self.assertEqual(result["title"], "Coffee tips")
        self.assertEqual(result["caption"], "Save these three coffee tips.")
        self.assertEqual(len(result["hashtags"]), 8)
        self.assertEqual(result["hashtags"][0], "#shorts")

    def test_request_model_defaults_to_auto_language_tiktok(self):
        body = VideoSocialMetadataRequest(video_subject="Test")

        self.assertEqual(body.language, "auto")
        self.assertEqual(body.platform, "tiktok")

    def test_request_model_rejects_oversized_social_metadata_fields(self):
        """
        外部 API 不能接受无限长的脚本和语言参数，否则会直接放大 LLM
        token 成本。schema 层先拦截，服务层再做内部调用兜底。
        """
        with self.assertRaises(ValidationError):
            VideoSocialMetadataRequest(video_subject="x" * 501)

        with self.assertRaises(ValidationError):
            VideoSocialMetadataRequest(video_subject="x", video_script="x" * 8001)

        with self.assertRaises(ValidationError):
            VideoSocialMetadataRequest(video_subject="x", language="x" * 65)

    def test_build_prompt_clamps_direct_service_inputs(self):
        prompt = llm.build_social_metadata_prompt(
            video_subject="x" * 600,
            video_script="y" * 9000,
            language="en",
        )

        self.assertIn("x" * llm.MAX_SOCIAL_SUBJECT_LENGTH, prompt)
        self.assertNotIn("x" * (llm.MAX_SOCIAL_SUBJECT_LENGTH + 1), prompt)
        self.assertIn("y" * llm.MAX_SOCIAL_SCRIPT_LENGTH, prompt)
        self.assertNotIn("y" * (llm.MAX_SOCIAL_SCRIPT_LENGTH + 1), prompt)

    def test_social_metadata_endpoint_response_shape(self):
        from fastapi.testclient import TestClient

        from app.asgi import app

        request_body = {
            "video_subject": "Tokyo coffee shops",
            "video_script": "Three quiet coffee shops for your next Tokyo morning.",
            "language": "en",
            "platform": "youtube_shorts",
        }
        llm_response = (
            '{"title":"3 Quiet Tokyo Coffee Shops",'
            '"caption":"Save these spots for your next Tokyo morning.",'
            '"hashtags":["#Tokyo","#Coffee","#Shorts"]}'
        )

        with patch.object(llm, "_generate_response", return_value=llm_response):
            response = TestClient(app).post(
                "/api/v1/social-metadata",
                json=request_body,
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "status": 200,
                "message": "success",
                "data": {
                    "title": "3 Quiet Tokyo Coffee Shops",
                    "caption": "Save these spots for your next Tokyo morning.",
                    "hashtags": ["#Tokyo", "#Coffee", "#Shorts"],
                },
            },
        )


FOUNDRY_KEY = os.environ.get("ANTHROPIC_FOUNDRY_API_KEY", "")
FOUNDRY_BASE = "https://amanrai-test-resource.services.ai.azure.com/anthropic"
FOUNDRY_MODEL = "azure_ai/claude-sonnet-4-6"


@unittest.skipUnless(
    RUN_INTEGRATION_TESTS and FOUNDRY_KEY,
    "MPT_RUN_INTEGRATION_TESTS and ANTHROPIC_FOUNDRY_API_KEY not set",
)
class TestLiteLLMLiveIntegration(unittest.TestCase):
    def setUp(self):
        self.original_app_config = dict(config.app)
        config.app["llm_provider"] = "litellm"
        config.app["litellm_model_name"] = FOUNDRY_MODEL
        os.environ["AZURE_AI_API_KEY"] = FOUNDRY_KEY
        os.environ["AZURE_AI_API_BASE"] = FOUNDRY_BASE

    def tearDown(self):
        config.app.clear()
        config.app.update(self.original_app_config)

    def test_live_litellm_completion(self):
        result = llm._generate_response("What is 2+2? Reply with just the number.")

        self.assertNotIn("Error:", result)
        self.assertIn("4", result)


class TestRetryWarningBoundary(unittest.TestCase):
    """'trying again' must not be logged on the last retry attempt."""

    def _trying_again_count(self, mock_logger: object, fragment: str) -> int:
        return sum(
            1 for call in mock_logger.warning.call_args_list if fragment in str(call)
        )

    def test_generate_script_no_spurious_warning_on_last_attempt(self):
        with (
            patch.object(
                llm,
                "_generate_response",
                side_effect=RuntimeError("provider unavailable"),
            ),
            patch.object(llm, "logger") as mock_logger,
        ):
            llm.generate_script(video_subject="test subject")

        count = self._trying_again_count(mock_logger, "trying again")
        self.assertEqual(
            count,
            llm._max_retries - 1,
            "Warning must not fire on the final attempt — no further retry will occur",
        )

    def test_generate_terms_no_spurious_warning_on_last_attempt(self):
        with (
            patch.object(
                llm,
                "_generate_response",
                side_effect=RuntimeError("provider unavailable"),
            ),
            patch.object(llm, "logger") as mock_logger,
        ):
            llm.generate_terms(
                video_subject="test subject",
                video_script="some script text",
            )

        count = self._trying_again_count(mock_logger, "trying again")
        self.assertEqual(
            count,
            llm._max_retries - 1,
            "Warning must not fire on the final attempt — no further retry will occur",
        )


if __name__ == "__main__":
    unittest.main()
