import json
import os
import sys
import tempfile
import tomllib
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import MagicMock, patch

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
from app.providers.llm.adapters import claude_code
from app.providers.llm.adapters import openai as openai_adapter
from app.providers.llm.response import _normalize_text_response
from app.providers.llm.transport import (
    DEFAULT_SUBSCRIPTION_TIMEOUT_SECONDS,
    coerce_subscription_timeout,
    sanitize_error_message,
)
from app.services import llm
from app.utils import utils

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
        result = _normalize_text_response(
            "\n  第一行\n第二行\n\n第三段  \n",
            "openai",
        )

        self.assertEqual(result, "第一行\n第二行\n\n第三段")

    def test_normalize_text_response_removes_think_blocks(self):
        """
        reasoning 模型可能返回 `<think>...</think>`。脚本生成链路必须只保留
        最终正文，避免思考过程进入字幕和配音。
        """
        result = _normalize_text_response(
            "<think>\nI should reason here.\n</think>\n测试成功",
            "minimax",
        )

        self.assertEqual(result, "测试成功")

    def test_normalize_text_response_preserves_text_around_spaced_think_close(self):
        result = _normalize_text_response(
            "First paragraph.\n\n<think>draft</think >Second paragraph.",
            "ollama",
        )
        self.assertEqual(result, "First paragraph.\n\nSecond paragraph.")

    def test_normalize_text_response_rejects_think_only_response(self):
        """
        如果模型只返回思考块而没有最终答案，应视为空内容，触发重试或明确错误。
        """
        with self.assertRaises(ValueError):
            _normalize_text_response("<think>hidden reasoning</think>", "minimax")

    def test_normalize_text_response_removes_unclosed_think_block(self):
        """
        某些网关可能因为截断只返回未闭合的 `<think>`。这种内容同样不能
        进入最终脚本；如果清理后没有正文，就应该按空响应处理。
        """
        with self.assertRaises(ValueError):
            _normalize_text_response("<think>hidden reasoning", "minimax")

    def test_normalize_text_response_removes_reasoning_before_unopened_close(self):
        """
        起始 `<think>` 位于对话模板中时，模型输出只包含推理和闭合标签。
        闭合标签之前的推理不能进入脚本；只有推理时同样按空响应处理。
        """
        result = _normalize_text_response(
            "The user wants a sea script. Let me plan.\n</think>\n\n"
            "The ocean is vast.\n\nIt covers our planet.",
            "deepseek",
        )

        self.assertEqual(result, "The ocean is vast.\n\nIt covers our planet.")
        with self.assertRaises(ValueError):
            _normalize_text_response("hidden reasoning\n</THINK>\n", "ollama")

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

    def test_generate_script_keeps_the_pause_tags_a_prompt_asks_for(self):
        """Edge TTS turns tags such as [pause: 2s] into silence, so they must survive."""
        response = "[Scene: Beach] Welcome. [pause: 2s] Let's begin (softly). (pause: 1s)"
        prompts = (
            {"video_script_prompt": "Put [pause: 2s] after the greeting."},
            {"custom_system_prompt": "Write narration with tags like [silence: 1s]."},
        )
        for prompt in prompts:
            with (
                self.subTest(prompt=prompt),
                patch.object(llm, "_generate_response", return_value=response),
            ):
                result = llm.generate_script("Tea", **prompt)

            self.assertEqual(
                utils.parse_script_with_pauses(result),
                [
                    ("speech", "Welcome."),
                    ("pause", 2.0),
                    ("speech", "Let's begin ."),
                    ("pause", 1.0),
                ],
            )

    def test_generate_script_removes_pause_tags_no_prompt_asks_for(self):
        """A model can also write "[pause]" as a stage direction of its own."""
        with patch.object(
            llm, "_generate_response", return_value="Welcome. [pause] Let's begin."
        ):
            result = llm.generate_script("Tea", video_script_prompt="Keep it calm.")

        self.assertEqual(result, "Welcome.  Let's begin.")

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

        with patch.object(openai_adapter, "OpenAI", side_effect=create):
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
                        openai_adapter,
                        constructor,
                        return_value=self._fake_client(),
                    ) as client_constructor,
                    patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
                openai_adapter, "OpenAI", return_value=self._fake_client()
            ) as client_constructor,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
        self.assertEqual(openrouter.default_model, "openrouter/free")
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
        brocoding = get_llm_provider("brocoding")
        self.assertEqual(brocoding.default_model, "deepseek-v4.1-flash")
        self.assertEqual(brocoding.default_base_url, "https://brocod.ing/v1")
        self.assertEqual(brocoding.adapter, "openai_compatible")
        self.assertTrue(brocoding.requires_api_key)
        self.assertEqual(brocoding.api_key_url, "https://brocod.ing/keys")
        self.assertEqual(brocoding.model_docs_url, "https://brocod.ing/models")
        inference_net = get_llm_provider("inference_net")
        self.assertEqual(inference_net.default_model, "deepseek-v4.1-flash")
        self.assertEqual(
            inference_net.default_base_url, "https://api.inference.net/v1"
        )
        self.assertEqual(inference_net.adapter, "openai_compatible")
        self.assertTrue(inference_net.requires_api_key)
        self.assertEqual(
            inference_net.api_key_url, "https://inference.net/dashboard/api-keys"
        )
        self.assertEqual(
            inference_net.model_docs_url, "https://inference.net/models"
        )
        airub = get_llm_provider("airub")
        self.assertEqual(airub.default_model, "gpt-5.4-mini")
        self.assertEqual(airub.default_base_url, "https://api.airub.ru/v1")
        self.assertEqual(airub.adapter, "openai_compatible")
        self.assertTrue(airub.requires_api_key)
        self.assertEqual(airub.api_key_url, "https://airub.ru/cabinet/keys")
        self.assertEqual(airub.model_docs_url, "https://airub.ru/models")
        bf16 = get_llm_provider("bf16")
        self.assertEqual(bf16.default_model, "qwen/qwen4-35b-a3b-uncensored")
        self.assertEqual(bf16.default_base_url, "https://api.bf16.ai/v1")
        self.assertEqual(bf16.adapter, "openai_compatible")
        self.assertTrue(bf16.requires_api_key)
        self.assertEqual(bf16.api_key_url, "https://bf16.ai/dashboard/keys")
        self.assertEqual(bf16.model_docs_url, "https://bf16.ai/models")
        kunavo = get_llm_provider("kunavo")
        self.assertEqual(kunavo.default_model, "claude-haiku-4-5")
        self.assertEqual(kunavo.default_base_url, "https://api.kunavo.com/v1")
        self.assertEqual(kunavo.adapter, "openai_compatible")
        self.assertTrue(kunavo.requires_api_key)
        self.assertEqual(kunavo.api_key_url, "https://kunavo.com/app/keys")
        self.assertEqual(kunavo.model_docs_url, "https://kunavo.com/models")
        ruapi = get_llm_provider("ruapi")
        self.assertEqual(ruapi.default_model, "deepseek-flash")
        self.assertEqual(ruapi.default_base_url, "https://www.ruapi.ai/v1")
        self.assertEqual(ruapi.adapter, "openai_compatible")
        self.assertTrue(ruapi.requires_api_key)
        self.assertEqual(ruapi.api_key_url, "https://www.ruapi.ai/console/token?lng=en")
        self.assertEqual(ruapi.model_docs_url, "https://www.ruapi.ai/pricing?lng=en")
        infer = get_llm_provider("infer")
        self.assertEqual(infer.default_model, "infer/gpt-6.2-sol:low-cost")
        self.assertEqual(infer.default_base_url, "https://infer.flow7.org/v1")
        self.assertEqual(infer.adapter, "openai_compatible")
        self.assertTrue(infer.requires_api_key)
        self.assertEqual(infer.api_key_url, "https://infer.flow7.org/app#/keys")
        self.assertEqual(infer.model_docs_url, "https://infer.flow7.org/models")
        fluence = get_llm_provider("fluence")
        self.assertEqual(fluence.default_model, "deepseek/deepseek-v4.1-flash")
        self.assertEqual(fluence.default_base_url, "https://api.fluence.cloud/v1")
        self.assertEqual(fluence.adapter, "openai_compatible")
        self.assertTrue(fluence.requires_api_key)
        self.assertEqual(fluence.api_key_url, "https://inference.fluence.cloud/app/keys")
        self.assertEqual(fluence.model_docs_url, "https://inference.fluence.cloud/models")
        atlara = get_llm_provider("atlara")
        self.assertEqual(atlara.default_model, "DeepSeek-V4.1-Flash")
        self.assertEqual(atlara.default_base_url, "https://api.atlara.ai/v1")
        self.assertEqual(atlara.adapter, "openai_compatible")
        self.assertTrue(atlara.requires_api_key)
        self.assertEqual(atlara.api_key_url, "https://cloud.atlara.ai")
        self.assertEqual(atlara.model_docs_url, "https://cloud.atlara.ai/docs")
        hopscotch = get_llm_provider("hopscotch")
        self.assertEqual(hopscotch.default_model, "z-ai/glm-5.3")
        self.assertEqual(hopscotch.default_base_url, "https://api.hopscotchlabs.ai/v1")
        self.assertEqual(hopscotch.adapter, "openai_compatible")
        self.assertTrue(hopscotch.requires_api_key)
        self.assertEqual(hopscotch.api_key_url, "https://platform.hopscotchlabs.ai/keys")
        self.assertEqual(hopscotch.model_docs_url, "https://hopscotchlabs.ai/models")
        beatapi = get_llm_provider("beatapi")
        self.assertEqual(beatapi.default_model, "deepseek-v4.1-flash")
        self.assertEqual(beatapi.default_base_url, "https://api.beatapi.io/v1")
        self.assertEqual(beatapi.adapter, "openai_compatible")
        self.assertTrue(beatapi.requires_api_key)
        self.assertEqual(beatapi.api_key_url, "https://beatapi.io/dashboard/apikeys")
        self.assertEqual(beatapi.model_docs_url, "https://docs.beatapi.io/text-api")
        droprouter = get_llm_provider("droprouter")
        self.assertEqual(droprouter.default_model, "gemini-3-5-flash-lite")
        self.assertEqual(droprouter.default_base_url, "https://droprouter.com/v1")
        self.assertEqual(droprouter.adapter, "openai_compatible")
        self.assertTrue(droprouter.requires_api_key)
        self.assertEqual(droprouter.api_key_url, "https://droprouter.com/")
        self.assertEqual(droprouter.model_docs_url, "https://droprouter.com/models")
        sidehop = get_llm_provider("sidehop")
        self.assertEqual(sidehop.default_model, "glm-5.3")
        self.assertEqual(sidehop.default_base_url, "https://api.sidehop.com/v1")
        self.assertEqual(sidehop.adapter, "openai_compatible")
        self.assertTrue(sidehop.requires_api_key)
        self.assertEqual(sidehop.api_key_url, "https://sidehop.com/dashboard/keys/")
        self.assertEqual(sidehop.model_docs_url, "https://sidehop.com/models/")
        gutsverse = get_llm_provider("gutsverse")
        self.assertEqual(gutsverse.default_model, "deepseek-v4.1-flash")
        self.assertEqual(gutsverse.default_base_url, "https://api.gutsverse.com/v1")
        self.assertEqual(gutsverse.adapter, "openai_compatible")
        self.assertTrue(gutsverse.requires_api_key)
        self.assertEqual(gutsverse.api_key_url, "https://gutsverse.com/console")
        self.assertEqual(gutsverse.model_docs_url, "https://gutsverse.com/models")
        aigrow = get_llm_provider("aigrow")
        self.assertEqual(aigrow.default_model, "claude-haiku-5.5")
        self.assertEqual(aigrow.default_base_url, "https://aigrow.gg/v1")
        self.assertEqual(aigrow.adapter, "openai_compatible")
        self.assertTrue(aigrow.requires_api_key)
        self.assertEqual(aigrow.api_key_url, "https://aigrow.gg/dashboard/api")
        self.assertEqual(aigrow.model_docs_url, "https://aigrow.gg/v1/models")
        bullmodel = get_llm_provider("bullmodel")
        self.assertEqual(bullmodel.default_model, "deepseek-v4.1-flash")
        self.assertEqual(bullmodel.default_base_url, "https://api.bullmodel.com/v1")
        self.assertEqual(bullmodel.adapter, "openai_compatible")
        self.assertTrue(bullmodel.requires_api_key)
        self.assertEqual(bullmodel.api_key_url, "https://www.bullmodel.com/console/")
        self.assertEqual(bullmodel.model_docs_url, "https://www.bullmodel.com/models")
        scenepond = get_llm_provider("scenepond")
        self.assertEqual(scenepond.default_model, "deepseek-flash")
        self.assertEqual(scenepond.default_base_url, "https://open.scenepond.ai/v1")
        self.assertEqual(scenepond.adapter, "openai_compatible")
        self.assertTrue(scenepond.requires_api_key)
        self.assertEqual(scenepond.api_key_url, "https://open.scenepond.ai/keys")
        self.assertEqual(scenepond.model_docs_url, "https://open.scenepond.ai/models")
        haryai = get_llm_provider("haryai")
        self.assertEqual(haryai.default_model, "deepseek-flash")
        self.assertEqual(haryai.default_base_url, "https://api.haryai.com/v1")
        self.assertEqual(haryai.adapter, "openai_compatible")
        self.assertTrue(haryai.requires_api_key)
        self.assertEqual(
            haryai.api_key_url,
            "https://haryai.com/signup?utm_source=moneyprinterturbo",
        )
        self.assertEqual(
            haryai.model_docs_url,
            "https://haryai.com/pricing?utm_source=moneyprinterturbo",
        )
        rapid_mlx = get_llm_provider("rapid_mlx")
        self.assertEqual(rapid_mlx.default_model, "")
        self.assertEqual(rapid_mlx.default_base_url, "http://127.0.0.1:8000/v1")
        self.assertEqual(rapid_mlx.adapter, "openai_compatible")
        self.assertFalse(rapid_mlx.requires_api_key)
        self.assertTrue(rapid_mlx.requires_model_name)
        dory2_metal = get_llm_provider("dory2_metal")
        self.assertEqual(dory2_metal.default_model, "dory2-4b")
        self.assertEqual(dory2_metal.default_base_url, "http://127.0.0.1:8427/v1")
        self.assertEqual(dory2_metal.adapter, "openai_compatible")
        self.assertFalse(dory2_metal.requires_api_key)
        xindu = get_llm_provider("xindu")
        self.assertEqual(xindu.default_model, "gpt-5.4-mini")
        self.assertEqual(xindu.default_base_url, "https://xindu.xyz/v1")
        self.assertEqual(xindu.adapter, "openai_compatible")
        self.assertTrue(xindu.requires_api_key)
        self.assertEqual(xindu.api_key_url, "https://xindu.xyz")
        self.assertEqual(xindu.model_docs_url, "https://xindu.xyz")
        ainestra = get_llm_provider("ainestra")
        self.assertEqual(ainestra.default_model, "deepseek-v4-pro")
        self.assertEqual(ainestra.default_base_url, "https://api.ainestracloud.com/v1")
        self.assertEqual(ainestra.adapter, "openai_compatible")
        self.assertTrue(ainestra.requires_api_key)
        self.assertEqual(ainestra.api_key_url, "https://ainestracloud.com/")
        self.assertEqual(ainestra.model_docs_url, "https://ainestracloud.com/models/")
        voight = get_llm_provider("voight")
        self.assertEqual(voight.default_model, "z-ai/glm-5.3-flash")
        self.assertEqual(voight.default_base_url, "https://gateway.voight.xyz/v1")
        self.assertEqual(voight.adapter, "openai_compatible")
        self.assertTrue(voight.requires_api_key)
        self.assertEqual(voight.api_key_url, "https://dashboard.voight.xyz/keys")
        self.assertEqual(voight.model_docs_url, "https://voight.xyz/models")
        flatkey = get_llm_provider("flatkey")
        self.assertEqual(flatkey.default_model, "deepseek-v4-1-flash-1214")
        self.assertEqual(flatkey.default_base_url, "https://router.flatkey.ai/v1")
        self.assertEqual(flatkey.adapter, "openai_compatible")
        self.assertTrue(flatkey.requires_api_key)
        self.assertEqual(
            flatkey.api_key_url,
            "https://console.flatkey.ai/sign-up?redirect=/keys&utm_source=moneyprinterturbo",
        )
        self.assertEqual(
            flatkey.model_docs_url,
            "https://flatkey.ai/models?utm_source=moneyprinterturbo",
        )
        builditomi = get_llm_provider("builditomi")
        self.assertEqual(builditomi.default_model, "arka-1.3-max")
        self.assertEqual(builditomi.default_base_url, "https://api.builditomi.com/v1")
        self.assertEqual(builditomi.adapter, "openai_compatible")
        self.assertTrue(builditomi.requires_api_key)
        self.assertEqual(builditomi.api_key_url, "https://arka.builditomi.com/keys")
        self.assertEqual(builditomi.model_docs_url, "https://arka.builditomi.com/docs")
        scrokroad = get_llm_provider("scrokroad")
        self.assertEqual(scrokroad.default_model, "deepseek-v4.1-flash")
        self.assertEqual(scrokroad.default_base_url, "https://api.scrokroad.com/v1")
        self.assertEqual(scrokroad.adapter, "openai_compatible")
        self.assertTrue(scrokroad.requires_api_key)
        self.assertEqual(scrokroad.api_key_url, "https://scrokroad.com/dashboard/keys")
        self.assertEqual(scrokroad.model_docs_url, "https://scrokroad.com/models")
        wafer = get_llm_provider("wafer")
        self.assertEqual(wafer.default_model, "DeepSeek-V4.1-Flash")
        self.assertEqual(wafer.default_base_url, "https://pass.wafer.ai/v1")
        self.assertEqual(wafer.adapter, "openai_compatible")
        self.assertTrue(wafer.requires_api_key)
        self.assertEqual(wafer.api_key_url, "https://app.wafer.ai")
        self.assertEqual(
            wafer.model_docs_url,
            "https://docs.wafer.ai/serverless#available-models",
        )
        aiapi_network = get_llm_provider("aiapi_network")
        self.assertEqual(aiapi_network.default_model, "deepseek-v4.1-flash-1214")
        self.assertEqual(aiapi_network.default_base_url, "https://api.aiapi.network/v1")
        self.assertEqual(aiapi_network.adapter, "openai_compatible")
        self.assertTrue(aiapi_network.requires_api_key)
        self.assertEqual(aiapi_network.api_key_url, "https://aiapi.network/keys")
        self.assertEqual(aiapi_network.model_docs_url, "https://aiapi.network/models")
        quicksilverpro = get_llm_provider("quicksilverpro")
        self.assertEqual(quicksilverpro.default_model, "deepseek-v4.1-flash-1214")
        self.assertEqual(
            quicksilverpro.default_base_url, "https://api.quicksilverpro.io/v1"
        )
        self.assertEqual(quicksilverpro.adapter, "openai_compatible")
        self.assertTrue(quicksilverpro.requires_api_key)
        self.assertEqual(
            quicksilverpro.api_key_url, "https://quicksilverpro.io/dashboard/"
        )
        self.assertEqual(
            quicksilverpro.model_docs_url, "https://quicksilverpro.io/models/"
        )
        saetta_ai = get_llm_provider("saetta_ai")
        self.assertEqual(saetta_ai.default_model, "saetta-ai")
        self.assertEqual(saetta_ai.default_base_url, "https://saettaai.com/api/v1")
        self.assertEqual(saetta_ai.adapter, "openai_compatible")
        self.assertTrue(saetta_ai.requires_api_key)
        self.assertEqual(saetta_ai.api_key_url, "https://saettaai.com/account?tab=keys")
        self.assertEqual(saetta_ai.model_docs_url, "https://saettaai.com/ai-docs.html")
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
        """下拉顺序按推荐、常用 API、聚合平台、本地部署和其它服务排列。"""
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
                "shengsuanyun",
                "volcengine",
                "apimart",
                "modelgo",
                "modelflare",
                "jalapeno",
                "hiapi",
                "hotapi",
                "88api",
                "a6api",
                "muse_spark",
                "deepseek",
                "qwen",
                "azure",
                "grok",
                "minimax",
                "mimo",
                "apixo",
                "apinebula",
                "infistar",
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
                "brocoding",
                "inference_net",
                "airub",
                "bf16",
                "kunavo",
                "ruapi",
                "infer",
                "fluence",
                "atlara",
                "hopscotch",
                "beatapi",
                "droprouter",
                "sidehop",
                "gutsverse",
                "aigrow",
                "bullmodel",
                "scenepond",
                "haryai",
                "xindu",
                "ainestra",
                "voight",
                "flatkey",
                "builditomi",
                "scrokroad",
                "wafer",
                "aiapi_network",
                "quicksilverpro",
                "saetta_ai",
                "ollama",
                "rapid_mlx",
                "dory2_metal",
                "claude_code",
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
            "Azure OpenAI",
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
        self.assertEqual(openrouter.default_model, "openrouter/free")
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

        # OpenRouter 已不再提供这些历史默认/推荐的免费模型；已保存的配置
        # 应迁移到 openrouter/free，而用户自定义的模型 ID 保持不变。
        openrouter = get_llm_provider("openrouter")
        for retired_model in ("minimax/minimax-m3:free", "z-ai/glm-5.2:free"):
            self.assertEqual(
                openrouter.resolve_model_name(retired_model), "openrouter/free"
            )
        self.assertEqual(
            openrouter.resolve_model_name("anthropic/claude-sonnet-4.5"),
            "anthropic/claude-sonnet-4.5",
        )
        # 只在官方 openrouter.ai（含 Base URL 留空）时迁移；自定义网关可能
        # 仍提供旧模型，保留用户填写的模型 ID。
        for official_base_url in ("", "https://openrouter.ai/api/v1/", "https://openrouter.ai/api"):
            self.assertEqual(
                openrouter.resolve_model_name("minimax/minimax-m3:free", official_base_url),
                "openrouter/free",
            )
        for gateway_base_url in ("http://127.0.0.1:8080/v1", "https://gateway.example/openrouter/v1"):
            self.assertEqual(
                openrouter.resolve_model_name("minimax/minimax-m3:free", gateway_base_url),
                "minimax/minimax-m3:free",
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

        with patch.object(openai_adapter, "OpenAI") as openai_client:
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

        with patch.object(openai_adapter, "OpenAI") as openai_client:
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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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

    def test_fluence_requires_its_own_api_key(self):
        """Fluence 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "fluence",
                "fluence_api_key": "",
                "fluence_base_url": "",
                "fluence_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_fluence_uses_default_base_url_and_model_id(self):
        """Fluence 使用默认地址，vendor/model 格式的模型 ID 原样发送。"""
        config.app.update(
            {
                "llm_provider": "fluence",
                "fluence_api_key": "fluence-test-key",
                "fluence_base_url": "",
                "fluence_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nfluence")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="fluence-test-key",
            base_url="https://api.fluence.cloud/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "deepseek/deepseek-v4.1-flash",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nfluence")

    def test_beatapi_requires_its_own_api_key(self):
        """BeatAPI 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "beatapi",
                "beatapi_api_key": "",
                "beatapi_base_url": "",
                "beatapi_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_beatapi_uses_default_base_url_and_model_id(self):
        """BeatAPI 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "beatapi",
                "beatapi_api_key": "beatapi-test-key",
                "beatapi_base_url": "",
                "beatapi_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nbeatapi")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="beatapi-test-key",
            base_url="https://api.beatapi.io/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "deepseek-v4.1-flash",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nbeatapi")

    def test_sidehop_requires_its_own_api_key(self):
        """Sidehop 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "sidehop",
                "sidehop_api_key": "",
                "sidehop_base_url": "",
                "sidehop_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_sidehop_uses_default_base_url_and_model_id(self):
        """Sidehop 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "sidehop",
                "sidehop_api_key": "sidehop-test-key",
                "sidehop_base_url": "",
                "sidehop_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nsidehop")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="sidehop-test-key",
            base_url="https://api.sidehop.com/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "glm-5.3",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nsidehop")

    def test_gutsverse_requires_its_own_api_key(self):
        """Guts Verse 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "gutsverse",
                "gutsverse_api_key": "",
                "gutsverse_base_url": "",
                "gutsverse_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_gutsverse_uses_default_base_url_and_model_id(self):
        """Guts Verse 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "gutsverse",
                "gutsverse_api_key": "gutsverse-test-key",
                "gutsverse_base_url": "",
                "gutsverse_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\ngutsverse")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="gutsverse-test-key",
            base_url="https://api.gutsverse.com/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "deepseek-v4.1-flash",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\ngutsverse")

    def test_scenepond_requires_its_own_api_key(self):
        """Scenepond 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "scenepond",
                "scenepond_api_key": "",
                "scenepond_base_url": "",
                "scenepond_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_scenepond_uses_default_base_url_and_model_id(self):
        """Scenepond 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "scenepond",
                "scenepond_api_key": "scenepond-test-key",
                "scenepond_base_url": "",
                "scenepond_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nscenepond")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="scenepond-test-key",
            base_url="https://open.scenepond.ai/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "deepseek-flash",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nscenepond")

    def test_ainestra_requires_its_own_api_key(self):
        """Ainestra Cloud 缺少 Key 时直接报错，不得回退到 OpenAI 配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "ainestra",
                "ainestra_api_key": "",
                "ainestra_base_url": "",
                "ainestra_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_ainestra_uses_default_base_url_and_model_id(self):
        """Ainestra Cloud 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "ainestra",
                "ainestra_api_key": "ainestra-test-key",
                "ainestra_base_url": "",
                "ainestra_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nainestra")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="ainestra-test-key",
            base_url="https://api.ainestracloud.com/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "deepseek-v4-pro",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nainestra")

    def test_ainestra_preserves_route_slug_model_id(self):
        """Ainestra Cloud 多分组 <route_slug>/<model> 模型 ID 原样透传给官方网关。"""
        config.app.update(
            {
                "llm_provider": "ainestra",
                "ainestra_api_key": "ainestra-test-key",
                "ainestra_base_url": "",
                "ainestra_model_name": "claude-max/claude-sonnet-5-6",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nslug")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Write script")

        openai_client.assert_called_once_with(
            api_key="ainestra-test-key",
            base_url="https://api.ainestracloud.com/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "claude-max/claude-sonnet-5-6",
                "messages": [{"role": "user", "content": "Write script"}],
            },
        )
        self.assertEqual(result, "hello\nslug")

    def test_wafer_requires_its_own_api_key(self):
        """Wafer 缺少 Key 时直接报错，不得回退到 OpenAI 配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "wafer",
                "wafer_api_key": "",
                "wafer_base_url": "",
                "wafer_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_wafer_uses_default_base_url_and_model_id(self):
        """Wafer 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "wafer",
                "wafer_api_key": "wafer-test-key",
                "wafer_base_url": "",
                "wafer_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nwafer")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="wafer-test-key",
            base_url="https://pass.wafer.ai/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "DeepSeek-V4.1-Flash",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nwafer")

    def test_haryai_requires_its_own_api_key(self):
        """HaryAI 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "haryai",
                "haryai_api_key": "",
                "haryai_base_url": "",
                "haryai_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_haryai_uses_default_base_url_and_model_id(self):
        """HaryAI 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "haryai",
                "haryai_api_key": "haryai-test-key",
                "haryai_base_url": "",
                "haryai_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nharyai")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="haryai-test-key",
            base_url="https://api.haryai.com/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "deepseek-flash",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nharyai")

    def test_flatkey_requires_its_own_api_key(self):
        """Flatkey 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "flatkey",
                "flatkey_api_key": "",
                "flatkey_base_url": "",
                "flatkey_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_flatkey_uses_default_base_url_and_model_id(self):
        """Flatkey 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "flatkey",
                "flatkey_api_key": "flatkey-test-key",
                "flatkey_base_url": "",
                "flatkey_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nflatkey")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="flatkey-test-key",
            base_url="https://router.flatkey.ai/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "deepseek-v4-1-flash-1214",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nflatkey")

    def test_aiapi_network_requires_its_own_api_key(self):
        """AI API 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "aiapi_network",
                "aiapi_network_api_key": "",
                "aiapi_network_base_url": "",
                "aiapi_network_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_aiapi_network_uses_default_base_url_and_model_id(self):
        """AI API 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "aiapi_network",
                "aiapi_network_api_key": "aiapi-network-test-key",
                "aiapi_network_base_url": "",
                "aiapi_network_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\naiapi")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="aiapi-network-test-key",
            base_url="https://api.aiapi.network/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "deepseek-v4.1-flash-1214",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\naiapi")

    def test_quicksilverpro_requires_its_own_api_key(self):
        """QuickSilver Pro 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "quicksilverpro",
                "quicksilverpro_api_key": "",
                "quicksilverpro_base_url": "",
                "quicksilverpro_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_quicksilverpro_uses_default_base_url_and_model_id(self):
        """QuickSilver Pro 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "quicksilverpro",
                "quicksilverpro_api_key": "quicksilverpro-test-key",
                "quicksilverpro_base_url": "",
                "quicksilverpro_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nquicksilverpro")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="quicksilverpro-test-key",
            base_url="https://api.quicksilverpro.io/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "deepseek-v4.1-flash-1214",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nquicksilverpro")

    def test_saetta_ai_requires_its_own_api_key(self):
        """Saetta AI 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "saetta_ai",
                "saetta_ai_api_key": "",
                "saetta_ai_base_url": "",
                "saetta_ai_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_saetta_ai_uses_default_base_url_and_model_id(self):
        """Saetta AI 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "saetta_ai",
                "saetta_ai_api_key": "saetta-ai-test-key",
                "saetta_ai_base_url": "",
                "saetta_ai_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nsaetta_ai")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="saetta-ai-test-key",
            base_url="https://saettaai.com/api/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "saetta-ai",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nsaetta_ai")

    def test_builditomi_requires_its_own_api_key(self):
        """BuildItOmi 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "builditomi",
                "builditomi_api_key": "",
                "builditomi_base_url": "",
                "builditomi_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_builditomi_uses_default_base_url_and_model_id(self):
        """BuildItOmi 使用默认地址与默认模型 ID，原样发送 OpenAI Chat Completions 请求。"""
        config.app.update(
            {
                "llm_provider": "builditomi",
                "builditomi_api_key": "builditomi-test-key",
                "builditomi_base_url": "",
                "builditomi_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nbuilditomi")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="builditomi-test-key",
            base_url="https://api.builditomi.com/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "arka-1.3-max",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nbuilditomi")

    def test_rapid_mlx_uses_local_default_without_api_key(self):
        """Rapid-MLX 默认连接本机服务，无需 Key，也不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "rapid_mlx",
                "rapid_mlx_api_key": "",
                "rapid_mlx_base_url": "",
                "rapid_mlx_model_name": "mlx-community/Qwen3.5-4B-MLX-4bit",
                "openai_api_key": "openai-config-key",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\nrapid-mlx")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="",
            base_url="http://127.0.0.1:8000/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "mlx-community/Qwen3.5-4B-MLX-4bit",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nrapid-mlx")

    def test_rapid_mlx_requires_model_name(self):
        """Rapid-MLX 未填写模型 ID 时直接报错，不发起请求。"""
        config.app.update(
            {
                "llm_provider": "rapid_mlx",
                "rapid_mlx_api_key": "",
                "rapid_mlx_base_url": "",
                "rapid_mlx_model_name": "",
            }
        )

        with patch.object(openai_adapter, "OpenAI") as openai_client:
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("model_name is not set", result)

    def test_dory2_metal_uses_local_defaults_without_api_key(self):
        """dory2-metal 默认连接本机服务和默认模型，无需 Key，也不得改用 OpenAI 的 Key。"""
        config.app.update(
            {
                "llm_provider": "dory2_metal",
                "dory2_metal_api_key": "",
                "dory2_metal_base_url": "",
                "dory2_metal_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )
        create = MagicMock(
            return_value=types.SimpleNamespace(
                choices=[
                    types.SimpleNamespace(
                        message=types.SimpleNamespace(content="hello")
                    )
                ]
            )
        )
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(
                openai_adapter, "OpenAI", return_value=fake_client
            ) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="",
            base_url="http://127.0.0.1:8427/v1",
        )
        create.assert_called_once_with(
            model="dory2-4b",
            messages=[{"role": "user", "content": "Say hello"}],
        )
        self.assertEqual(result, "hello")

    def test_infer_requires_its_own_api_key(self):
        """Infer 缺少 Key 时直接报错，不得改用 OpenAI 的配置或环境变量中的 Key。"""
        config.app.update(
            {
                "llm_provider": "infer",
                "infer_api_key": "",
                "infer_base_url": "",
                "infer_model_name": "",
                "openai_api_key": "openai-config-key",
            }
        )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "openai-env-key"}),
            patch.object(openai_adapter, "OpenAI") as openai_client,
        ):
            result = llm._generate_response("test")

        openai_client.assert_not_called()
        self.assertIn("api_key is not set", result)

    def test_infer_uses_default_base_url_and_model_id(self):
        """Infer 使用默认地址，模型 ID（含线路后缀）原样发送。"""
        config.app.update(
            {
                "llm_provider": "infer",
                "infer_api_key": "infer-test-key",
                "infer_base_url": "",
                "infer_model_name": "",
            }
        )

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="hello\ninfer")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="infer-test-key",
            base_url="https://infer.flow7.org/v1",
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "infer/gpt-6.2-sol:low-cost",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\ninfer")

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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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

        with patch.object(openai_adapter, "OpenAI") as openai_client:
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

        with patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client:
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

        result = sanitize_error_message(message)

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

        result = sanitize_error_message(message)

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

        with patch.object(openai_adapter, "OpenAI", return_value=fake_client):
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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="openrouter-key",
            base_url="https://openrouter.ai/api/v1",
            default_headers={
                "HTTP-Referer": "https://github.com/harry0703/MoneyPrinterTurbo",
                "X-OpenRouter-Title": "MoneyPrinterTurbo",
            },
        )
        self.assertEqual(
            fake_completions.kwargs,
            {
                "model": "openrouter/free",
                "messages": [{"role": "user", "content": "Say hello"}],
            },
        )
        self.assertEqual(result, "hello\nopenrouter")

    def test_openrouter_migrates_retired_saved_model(self):
        """
        A config saved with the former default must not keep requesting a
        model OpenRouter no longer serves; it falls back to openrouter/free.
        """
        config.app["llm_provider"] = "openrouter"
        config.app["openrouter_api_key"] = "openrouter-key"
        config.app["openrouter_base_url"] = ""
        config.app["openrouter_model_name"] = "minimax/minimax-m3:free"

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="migrated")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(openai_adapter, "OpenAI", return_value=fake_client),
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        self.assertEqual(fake_completions.kwargs["model"], "openrouter/free")
        self.assertEqual(result, "migrated")

    def test_openrouter_custom_gateway_keeps_saved_model_and_gets_no_attribution(self):
        """
        A custom Base URL may still serve a model OpenRouter retired, so the
        saved ID is sent as typed, and OpenRouter's attribution headers are
        not sent to that gateway.
        """
        config.app["llm_provider"] = "openrouter"
        config.app["openrouter_api_key"] = "gateway-key"
        config.app["openrouter_base_url"] = "http://127.0.0.1:8080/v1"
        config.app["openrouter_model_name"] = "minimax/minimax-m3:free"

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="gateway")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            result = llm._generate_response("Say hello")

        openai_client.assert_called_once_with(
            api_key="gateway-key",
            base_url="http://127.0.0.1:8080/v1",
        )
        self.assertEqual(fake_completions.kwargs["model"], "minimax/minimax-m3:free")
        self.assertEqual(result, "gateway")

    def test_openrouter_official_base_url_migrates_and_sends_attribution(self):
        """An explicit official Base URL behaves like the blank default."""
        config.app["llm_provider"] = "openrouter"
        config.app["openrouter_api_key"] = "openrouter-key"
        config.app["openrouter_base_url"] = "https://openrouter.ai/api/v1/"
        config.app["openrouter_model_name"] = "z-ai/glm-5.2:free"

        class FakeCompletions:
            def create(self, **kwargs):
                self.kwargs = kwargs
                message = types.SimpleNamespace(content="official")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_completions = FakeCompletions()
        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=fake_completions)
        )

        with (
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            llm._generate_response("Say hello")

        self.assertEqual(fake_completions.kwargs["model"], "openrouter/free")
        self.assertEqual(
            openai_client.call_args.kwargs["default_headers"],
            {
                "HTTP-Referer": "https://github.com/harry0703/MoneyPrinterTurbo",
                "X-OpenRouter-Title": "MoneyPrinterTurbo",
            },
        )

    def test_attribution_headers_are_not_sent_to_other_openai_compatible_providers(self):
        """
        OpenRouter's app attribution headers are declared on the OpenRouter
        provider only; another OpenAI-compatible provider gets a client
        without default_headers.
        """
        config.app["llm_provider"] = "deepseek"
        config.app["deepseek_api_key"] = "deepseek-key"
        config.app["deepseek_base_url"] = ""
        config.app["deepseek_model_name"] = ""

        class FakeCompletions:
            def create(self, **kwargs):
                message = types.SimpleNamespace(content="hello")
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=FakeCompletions())
        )

        with (
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
        ):
            llm._generate_response("Say hello")

        self.assertNotIn("default_headers", openai_client.call_args.kwargs)

    def test_a6api_requires_its_own_token_and_preserves_model_case(self):
        settings = {"llm_provider": "a6api", "openai_api_key": "unrelated-key"}
        with patch.object(openai_adapter, "generate", return_value="OK") as generate:
            error = llm._generate_response("生成文案", app_config=settings)
            self.assertIn("a6api: api_key is not set", error)
            generate.assert_not_called()

            settings["a6api_api_key"] = "fixture-key"
            for model in ("", "Vendor/Model-X"):
                with self.subTest(model=model):
                    settings["a6api_model_name"] = model
                    result = llm._generate_response("生成文案", app_config=settings)
                    self.assertEqual(result, "OK")
                    arguments = generate.call_args.kwargs
                    self.assertEqual(arguments["adapter"], "openai_compatible")
                    self.assertEqual(arguments["api_key"], "fixture-key")
                    self.assertEqual(arguments["base_url"], "https://a6api666.top/v1")
                    self.assertEqual(arguments["model_name"], model or "deepseek-v4-flash")

    def test_kunavo_uses_its_own_key_and_chat_defaults(self):
        settings = {
            "llm_provider": "kunavo",
            "openai_api_key": "unrelated-key",
            "kunavo_base_url": "",
            "kunavo_model_name": "",
        }
        with patch.object(openai_adapter, "generate", return_value="OK") as generate:
            error = llm._generate_response("Write a script", app_config=settings)
            self.assertIn("api_key is not set", error)
            generate.assert_not_called()

            settings["kunavo_api_key"] = "fixture-key"
            result = llm._generate_response("Write a script", app_config=settings)

        self.assertEqual(result, "OK")
        generate.assert_called_once()
        arguments = generate.call_args.kwargs
        self.assertEqual(arguments["api_key"], "fixture-key")
        self.assertEqual(arguments["base_url"], "https://api.kunavo.com/v1")
        self.assertEqual(arguments["model_name"], "claude-haiku-4-5")

    def test_aigrow_uses_its_own_key_and_chat_defaults(self):
        settings = {
            "llm_provider": "aigrow",
            "openai_api_key": "unrelated-key",
            "aigrow_base_url": "",
            "aigrow_model_name": "",
        }
        with patch.object(openai_adapter, "generate", return_value="OK") as generate:
            error = llm._generate_response("Write a script", app_config=settings)
            self.assertIn("api_key is not set", error)
            generate.assert_not_called()

            settings["aigrow_api_key"] = "fixture-key"
            result = llm._generate_response("Write a script", app_config=settings)

        self.assertEqual(result, "OK")
        generate.assert_called_once()
        arguments = generate.call_args.kwargs
        self.assertEqual(arguments["adapter"], "openai_compatible")
        self.assertEqual(arguments["api_key"], "fixture-key")
        self.assertEqual(arguments["base_url"], "https://aigrow.gg/v1")
        self.assertEqual(arguments["model_name"], "claude-haiku-5.5")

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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
            patch.object(openai_adapter, "OpenAI", return_value=fake_client) as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
            patch.object(openai_adapter, "AzureOpenAI", return_value=fake_client) as azure_client,
            patch.object(openai_adapter, "OpenAI") as openai_client,
            patch.object(openai_adapter, "ChatCompletion", types.SimpleNamespace),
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
        for provider in ("g" + "4f", "iflytek", "yapi"):
            with self.subTest(provider=provider):
                config.app["llm_provider"] = provider
                with patch.object(openai_adapter, "OpenAI") as client:
                    result = llm._generate_response("test")
                self.assertEqual(result, f"Error: {provider}: unsupported llm provider")
                client.assert_not_called()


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
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
                "run",
                return_value=self._completed(stdout=self._cli_payload("Hello world")),
            ) as run,
        ):
            self.assertEqual(llm._generate_response("write something"), "Hello world")

        command = run.call_args.args[0]
        self.assertEqual(command[0], "/usr/bin/claude")
        self.assertIn("-p", command)
        self.assertEqual(
            run.call_args.kwargs["timeout"], DEFAULT_SUBSCRIPTION_TIMEOUT_SECONDS
        )

    def test_generation_disables_tools_and_user_customizations(self):
        """纯文本生成必须关闭全部工具和用户级定制，避免读写文件或加载 skills。"""
        with (
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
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
            claude_code.CLAUDE_CODE_SYSTEM_PROMPT,
        )

    def test_prompt_is_sent_through_stdin_not_argv(self):
        """Windows 上 npm 安装的 claude 是 claude.cmd，cmd.exe 会在第一个换行处截断
        参数，多行 prompt 及其后的隔离参数都会丢失，因此 prompt 必须走 stdin。"""
        prompt = "# Role: Generator\n\n## Goals:\nwrite something"
        with (
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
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
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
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
            "ANTHROPIC_API_KEY": "sk-synthetic-api-key",
            "ANTHROPIC_BASE_URL": "https://proxy.example.com",
            "CLAUDE_CODE_USE_BEDROCK": "1",
            "CLAUDE_CODE_OAUTH_TOKEN": "sk-synthetic-oauth-token",
        }
        env, removed = claude_code.build_claude_code_env(polluted)

        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("ANTHROPIC_BASE_URL", env)
        self.assertNotIn("CLAUDE_CODE_USE_BEDROCK", env)
        # 订阅令牌是容器内唯一的鉴权方式，必须保留。
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "sk-synthetic-oauth-token")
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
        env, removed = claude_code.build_claude_code_env({"PATH": "/usr/bin", **switches})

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
        env, removed = claude_code.build_claude_code_env(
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
        env, removed = claude_code.build_claude_code_env({"PATH": "/usr/bin", **bypasses})
        self.assertEqual(env, {"PATH": "/usr/bin"})
        self.assertCountEqual(removed, list(bypasses))

    def test_credential_location_variables_are_preserved(self):
        """*_CONFIG_DIR 只指明凭证位置，剔除反而会让已登录的订阅失效。"""
        preserved = {
            "ANTHROPIC_CONFIG_DIR": "/home/user/.config/anthropic",
            "CLAUDE_CONFIG_DIR": "/home/user/.claude",
            "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01",
        }
        env, removed = claude_code.build_claude_code_env(dict(preserved))
        self.assertEqual(env, preserved)
        self.assertEqual(removed, [])

    def test_unrelated_variables_are_never_removed(self):
        """过滤只针对鉴权和供应商开关，不应影响 PATH、代理等常规变量。"""
        env, removed = claude_code.build_claude_code_env(
            {"PATH": "/usr/bin", "HTTPS_PROXY": "http://proxy:3128", "HOME": "/root"}
        )
        self.assertEqual(
            env,
            {"PATH": "/usr/bin", "HTTPS_PROXY": "http://proxy:3128", "HOME": "/root"},
        )
        self.assertEqual(removed, [])

    def test_clean_environment_is_left_unchanged(self):
        env, removed = claude_code.build_claude_code_env({"PATH": "/usr/bin"})
        self.assertEqual(env, {"PATH": "/usr/bin"})
        self.assertEqual(removed, [])

    def test_subprocess_receives_sanitized_environment(self):
        """适配器必须真的把清理后的环境传给子进程，而不只是计算一遍。"""
        with (
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.dict(
                os.environ, {"ANTHROPIC_API_KEY": "sk-ant-api03-x"}, clear=False
            ),
            patch.object(
                claude_code.subprocess,
                "run",
                return_value=self._completed(stdout=self._cli_payload("ok")),
            ) as run,
        ):
            llm._generate_response("write something")

        self.assertNotIn("ANTHROPIC_API_KEY", run.call_args.kwargs["env"])

    # ------------------------------------------------------- timeout config
    def test_timeout_accepts_numeric_and_string_values(self):
        """TOML 里 300 是 int，"300" 是 str，两种写法都必须支持。"""
        self.assertEqual(coerce_subscription_timeout(300, "claude_code_timeout"), 300.0)
        self.assertEqual(coerce_subscription_timeout(300.5, "claude_code_timeout"), 300.5)
        self.assertEqual(coerce_subscription_timeout("300", "claude_code_timeout"), 300.0)
        self.assertEqual(coerce_subscription_timeout("  300  ", "claude_code_timeout"), 300.0)
        self.assertEqual(
            coerce_subscription_timeout("", "claude_code_timeout"), DEFAULT_SUBSCRIPTION_TIMEOUT_SECONDS
        )
        self.assertEqual(
            coerce_subscription_timeout(None, "claude_code_timeout"), DEFAULT_SUBSCRIPTION_TIMEOUT_SECONDS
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
                    coerce_subscription_timeout(invalid, "claude_code_timeout")

    def test_integer_timeout_in_config_is_accepted(self):
        """回归测试：int 超时曾触发 'int' object has no attribute 'strip'。"""
        config.app["claude_code_timeout"] = 30
        with (
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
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
                with patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"):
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
        with patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"):
            response = llm._generate_response("write something")
        self.assertIn("claude_code_timeout", response)
        self.assertTrue(response.startswith("Error:"), response)

    # -------------------------------------------------------- failure modes
    def test_missing_cli_reports_actionable_error(self):
        with (
            patch.object(claude_code.shutil, "which", return_value=None),
            patch.object(claude_code.os.path, "isfile", return_value=False),
        ):
            response = llm._generate_response("write something")
        self.assertIn("claude CLI not found", response)

    def test_missing_login_reports_setup_token_hint(self):
        """容器内无法执行交互式 /login，错误提示必须给出可用的替代方式。"""
        payload = self._cli_payload("Not logged in · Please run /login", is_error=True)
        with (
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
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
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
                "run",
                return_value=self._completed(stdout=payload, returncode=1),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("usage limit reached", response)

    def test_timeout_is_reported_with_configured_seconds(self):
        config.app["claude_code_timeout"] = 12
        with (
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
                "run",
                side_effect=claude_code.subprocess.TimeoutExpired(cmd="claude", timeout=12),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("timed out after 12s", response)

    def test_malformed_output_is_reported_instead_of_crashing(self):
        with (
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
                "run",
                return_value=self._completed(stdout="not json at all"),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("invalid response", response)

    def test_non_object_json_output_is_reported_instead_of_crashing(self):
        for stdout in ("[]", '"hello"', "123", "true"):
            with self.subTest(stdout=stdout):
                with (
                    patch.object(
                        claude_code.shutil, "which", return_value="/usr/bin/claude"
                    ),
                    patch.object(
                        claude_code.subprocess,
                        "run",
                        return_value=self._completed(stdout=stdout),
                    ),
                ):
                    response = llm._generate_response("write something")
                self.assertIn("invalid response", response)

        with (
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
                "run",
                return_value=self._completed(stdout="[]", stderr="boom", returncode=1),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("exited with code 1", response)
        self.assertIn("boom", response)

    def test_empty_output_is_reported(self):
        with (
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess, "run", return_value=self._completed(stdout="   ")
            ),
        ):
            response = llm._generate_response("write something")
        self.assertTrue(response.startswith("Error:"), response)

    def test_unsupported_cli_version_reports_upgrade_hint(self):
        """旧版 CLI 没有 --tools / --safe-mode，应提示升级而不是丢出裸 stderr。"""
        with (
            patch.object(claude_code.shutil, "which", return_value="/usr/bin/claude"),
            patch.object(
                claude_code.subprocess,
                "run",
                return_value=self._completed(
                    stderr="error: unknown option '--safe-mode'", returncode=1
                ),
            ),
        ):
            response = llm._generate_response("write something")
        self.assertIn("upgrade", response.lower())
        self.assertIn(claude_code.CLAUDE_CODE_MIN_CLI_VERSION, response)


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
