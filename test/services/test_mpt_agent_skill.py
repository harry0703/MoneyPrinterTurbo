import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.models.llm_provider import LLM_PROVIDER_REGISTRY
from app.providers.material.registry import CLI_VIDEO_SOURCES


SKILL_SCRIPT = (
    Path(__file__).parent.parent.parent / "docs" / "skill" / "mpt_agent.py"
)
SKILL_DOCUMENT = SKILL_SCRIPT.with_name("SKILL.md")
SPEC = importlib.util.spec_from_file_location("mpt_agent_skill", SKILL_SCRIPT)
mpt_agent = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(mpt_agent)


MINIMAL_CONFIG = """\
llm_provider = "moonshot"
moonshot_api_key = ""
deepseek_api_key = ""
pexels_api_keys = []
pixabay_api_keys = []
coverr_api_keys = []
volcengine_seedance_api_key = ""
ofox_api_key = ""
metaso_minimax_api_key = ""
muapi_api_key = ""
useapi_api_token = ""
infistar_video_api_key = ""
jalapeno_api_key = ""
jalapeno_video_api_key = ""
openai_image_base_url = ""
openai_image_model = ""
openai_image_api_keys = []
oneapi_api_key = ""
oneapi_base_url = ""
oneapi_model_name = ""
"""


class TestMptAgentSkill(unittest.TestCase):
    def test_repeated_source_options_follow_the_actual_cli_last_value(self):
        import cli

        for last_source in ("local", "pexels"):
            first_source = "pexels" if last_source == "local" else "local"
            for first_equals in (False, True):
                for last_equals in (False, True):
                    with self.subTest(last_source=last_source, first_equals=first_equals, last_equals=last_equals):
                        forwarded = ([f"--video-source={first_source}"] if first_equals
                                     else ["--video-source", first_source])
                        forwarded += ([f"--video-source={last_source}"] if last_equals
                                      else ["--video-source", last_source])
                        if last_source == "local":
                            forwarded += ["--video-materials", "./owned.mp4"]
                        actual = cli.parse_args(["--video-subject", "owned topic", *forwarded])
                        parsed = mpt_agent.parse_args(["--subject", "owned topic", "--", *forwarded])
                        self.assertEqual(parsed.cli_args, forwarded)
                        self.assertEqual(mpt_agent.selected_video_source(parsed.cli_args), actual.video_source)
                        with tempfile.TemporaryDirectory() as temp_dir:
                            config = Path(temp_dir) / "config.toml"
                            text = '[app]\nllm_provider = "ollama"\n'
                            if last_source == "pexels":
                                text += 'pexels_api_keys = ["owned-fixture-key"]\n'
                            config.write_text(text, encoding="utf-8")
                            provider, missing = mpt_agent.missing_config(config, parsed.cli_args)
                            self.assertEqual((provider, missing), ("ollama", []))

    def test_helper_main_accepts_keyless_local_override_after_source_defaults(self):
        for forwarded in (
            ["--video-source", "pexels", "--video-source=local", "--video-materials", "./owned.mp4"],
            ["--video-source=pexels", "--video-source", "local", "--video-materials", "./owned.mp4"],
        ):
            with self.subTest(forwarded=forwarded), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir) / "project"
                self.create_project(root)
                (root / "config.toml").write_text('[app]\nllm_provider = "ollama"\n', encoding="utf-8")
                video, task, log = root / "owned.mp4", root / "task", root / "log"
                video.write_bytes(b"owned output boundary fixture")
                manifest = root / "result.json"
                with (
                    patch.dict(os.environ, {}, clear=True),
                    patch.object(mpt_agent, "validate_pexels_config", wraps=mpt_agent.validate_pexels_config) as validation,
                    patch.object(mpt_agent, "generate_video", return_value=([video], task, log, manifest)) as generate,
                    patch.object(mpt_agent.urllib.request, "urlopen", side_effect=AssertionError("local source must not probe Pexels")),
                    redirect_stdout(io.StringIO()),
                ):
                    status = mpt_agent.main(["--subject", "owned topic", "--root", str(root), "--", *forwarded])
                self.assertEqual(status, 0)
                validation.assert_called_once()
                generate.assert_called_once_with(root.resolve(), "owned topic", forwarded)

    def test_source_option_default_and_single_value_controls(self):
        import cli

        for forwarded in ([], ["--video-source", "pexels"], ["--video-source=pexels"],
                          ["--video-source", "local", "--video-materials", "./owned.mp4"]):
            with self.subTest(forwarded=forwarded):
                actual = cli.parse_args(["--video-subject", "owned topic", *forwarded])
                self.assertEqual(mpt_agent.selected_video_source(forwarded), actual.video_source)

    def create_project(self, root: Path) -> None:
        """创建足够完成安装和配置检查的最小项目结构。"""
        root.mkdir()
        (root / "cli.py").write_text("", encoding="utf-8")
        (root / "config.example.toml").write_text(
            MINIMAL_CONFIG, encoding="utf-8"
        )

    class FakeHttpResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

    def test_toml_literal_provider_and_multiline_key_arrays(self):
        # These are valid TOML configurations understood by the backend loader.
        for text in (
            "[app]\nllm_provider = 'ollama'\npexels_api_keys = [\n 'fixture#key', # comment\n]\n",
            '[app]\n"llm_provider" = "ollama"\npexels_api_keys = ["fixture#key"]\n',
        ):
            with self.subTest(text=text), tempfile.TemporaryDirectory() as directory:
                config_path = Path(directory) / "config.toml"
                config_path.write_text(text, encoding="utf-8")
                with patch.dict(os.environ, {}, clear=True):
                    self.assertEqual(mpt_agent.reuse_existing_llm_provider(config_path), "ollama")
                    self.assertEqual(mpt_agent.missing_config(config_path, ["--video-source", "local", "--video-materials", directory]), ("ollama", []))
                    with patch.object(mpt_agent, "_validate_pexels_key", return_value="valid") as validate:
                        self.assertTrue(mpt_agent.validate_pexels_config(config_path, []))
                    validate.assert_called_once_with("fixture#key")
                self.assertEqual(config_path.read_text(encoding="utf-8"), text)

    def test_config_reader_uses_app_table_not_unrelated_provider_fields(self):
        text = "[other]\nllm_provider = 'moonshot'\n[app]\nllm_provider = 'ollama'\n"
        self.assertEqual(mpt_agent._plain_config_value(text, "llm_provider"), "ollama")

    def test_config_reader_reports_invalid_toml_without_echoing_contents(self):
        with self.assertRaises(mpt_agent.SkillError) as error:
            mpt_agent._plain_config_value("[app]\nllm_provider = 'fixture\n", "llm_provider")
        self.assertNotIn("fixture", str(error.exception))
        self.assertIn("TOML", str(error.exception))

    def test_skill_runs_helper_from_its_working_directory(self):
        """确保 Windows Agent 不会在命令中嵌入易被破坏的绝对路径。"""
        text = SKILL_DOCUMENT.read_text(encoding="utf-8")

        self.assertIn(
            'uv run --no-project --python 3.11 python mpt_agent.py --subject',
            text,
        )
        self.assertIn("workdir=SKILL_DIR", text)
        self.assertNotIn('python "<SKILL_DIR>/mpt_agent.py"', text)

    def test_first_run_only_requests_missing_api_keys(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "MoneyPrinterTurbo"
            self.create_project(root)
            output = io.StringIO()

            with patch.dict(os.environ, {}, clear=True), redirect_stdout(output):
                code = mpt_agent.main(
                    ["--subject", "人工智能如何改变生活", "--root", str(root)]
                )

            self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
            text = output.getvalue()
            self.assertIn("MPT_NEEDS_INPUT", text)
            self.assertIn("MISSING=moonshot_api_key", text)
            self.assertIn("MISSING=pexels_api_keys", text)
            self.assertIn("LLM_PROVIDER_OPTION=deepseek|DeepSeek|", text)
            self.assertIn(
                "LLM_PROVIDER_OPTION=oneapi|Other OpenAI-compatible provider|",
                text,
            )
            self.assertNotIn("Alibaba Cloud Qwen", text)
            self.assertNotIn("Microsoft Azure OpenAI", text)
            self.assertNotIn("xAI Grok", text)
            self.assertIn(
                f"PEXELS_API_KEY_URL={mpt_agent.PEXELS_API_KEY_URL}", text
            )

    def test_environment_keys_are_written_without_being_logged(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(MINIMAL_CONFIG, encoding="utf-8")
            output = io.StringIO()
            llm_key = "secret-llm-key"
            pexels_key = "secret-pexels-key"
            seedance_key = "secret-ark-key"
            metaso_key = "secret-metaso-key"
            muapi_key = "secret-muapi-key"
            useapi_token = "secret-useapi-token"

            with patch.dict(
                os.environ,
                {
                    "MPT_LLM_PROVIDER": "deepseek",
                    "MPT_LLM_API_KEY": llm_key,
                    "MPT_PEXELS_API_KEY": pexels_key,
                    "MPT_VOLCENGINE_ARK_API_KEY": seedance_key,
                    "MPT_METASO_MINIMAX_API_KEY": metaso_key,
                    "MPT_MUAPI_API_KEY": muapi_key,
                    "MPT_USEAPI_TOKEN": useapi_token,
                },
                clear=True,
            ), redirect_stdout(output):
                mpt_agent.apply_environment_config(config_path)

            config = config_path.read_text(encoding="utf-8")
            self.assertIn('llm_provider = "deepseek"', config)
            self.assertIn(f'deepseek_api_key = "{llm_key}"', config)
            self.assertIn(f'pexels_api_keys = ["{pexels_key}"]', config)
            self.assertIn(
                f'volcengine_seedance_api_key = "{seedance_key}"', config
            )
            self.assertIn(f'metaso_minimax_api_key = "{metaso_key}"', config)
            self.assertIn(f'muapi_api_key = "{muapi_key}"', config)
            self.assertIn(f'useapi_api_token = "{useapi_token}"', config)
            self.assertNotIn(useapi_token, output.getvalue())
            self.assertNotIn(llm_key, output.getvalue())
            self.assertNotIn(pexels_key, output.getvalue())
            self.assertNotIn(seedance_key, output.getvalue())
            self.assertNotIn(metaso_key, output.getvalue())
            self.assertNotIn(muapi_key, output.getvalue())

    def test_material_key_check_matches_selected_source(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ).replace("pixabay_api_keys = []", 'pixabay_api_keys = ["key"]'),
                encoding="utf-8",
            )

            _, default_missing = mpt_agent.missing_config(config_path, [])
            _, pixabay_missing = mpt_agent.missing_config(
                config_path, ["--video-source", "pixabay"]
            )

            self.assertEqual(default_missing, ["pexels_api_keys"])
            self.assertEqual(pixabay_missing, [])

    def test_local_video_source_requires_video_materials(self):
        """本地素材源必须提供 --video-materials，否则应提前报错。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(
                mpt_agent.SkillError, "--video-materials"
            ):
                mpt_agent.missing_config(config_path, ["--video-source", "local"])

            _, missing = mpt_agent.missing_config(
                config_path,
                ["--video-source", "local", "--video-materials", "./clips"],
            )
            _, missing_eq = mpt_agent.missing_config(
                config_path,
                ["--video-source=local", "--video-materials=./clips"],
            )
            self.assertEqual(missing, [])
            self.assertEqual(missing_eq, [])

    def test_openai_image_source_accepts_keyless_local_gateway(self):
        """文生图素材源只需要端点与模型名，本地网关允许不配置 API Key。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                )
                .replace(
                    'openai_image_base_url = ""',
                    'openai_image_base_url = "http://127.0.0.1:7860/v1"',
                )
                .replace(
                    'openai_image_model = ""', 'openai_image_model = "local-sd"'
                ),
                encoding="utf-8",
            )

            _, missing = mpt_agent.missing_config(
                config_path, ["--video-source", "openai_image"]
            )

            self.assertEqual(missing, [])

    def test_missing_openai_image_inputs_report_endpoint_and_model(self):
        """端点或模型名缺失时必须回报字段名，且不能把可选的 Key 当作缺失。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )

            _, missing = mpt_agent.missing_config(
                config_path, ["--video-source", "openai_image"]
            )
            output = io.StringIO()
            with redirect_stdout(output):
                code = mpt_agent.report_missing_config("moonshot", missing)

            self.assertEqual(
                missing, ["openai_image_base_url", "openai_image_model"]
            )
            self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
            self.assertIn("OPENAI_IMAGE_REQUIRED=", output.getvalue())
            self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", output.getvalue())

    def test_ofox_source_requires_key_and_explicit_charge_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )

            with patch.dict(os.environ, {}, clear=True):
                _, missing = mpt_agent.missing_config(
                    config_path, ["--video-source", "ofox"]
                )
            self.assertEqual(missing, ["ofox_api_key", "confirm_ofox_charge"])

            config_path.write_text(
                config_path.read_text(encoding="utf-8").replace(
                    'ofox_api_key = ""', 'ofox_api_key = "configured"'
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                _, confirmed_missing = mpt_agent.missing_config(
                    config_path,
                    ["--video-source", "ofox", "--confirm-ofox-charge"],
                )
            self.assertEqual(confirmed_missing, [])

    def test_ofox_source_accepts_the_provider_specific_environment_key(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )

            with patch.dict(
                os.environ,
                {"OFOX_API_KEY": "environment-ofox-key"},
                clear=True,
            ):
                _, missing = mpt_agent.missing_config(
                    config_path,
                    ["--video-source", "ofox", "--confirm-ofox-charge"],
                )

            self.assertEqual(missing, [])

    def test_ofox_environment_key_is_written_without_leaking_to_output(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(MINIMAL_CONFIG, encoding="utf-8")
            ofox_key = "secret-ofox-key"
            output = io.StringIO()

            with patch.dict(
                os.environ,
                {"MPT_OFOX_API_KEY": ofox_key},
                clear=True,
            ), redirect_stdout(output):
                mpt_agent.apply_environment_config(config_path)

            config = config_path.read_text(encoding="utf-8")
            self.assertIn(f'ofox_api_key = "{ofox_key}"', config)
            self.assertNotIn(ofox_key, output.getvalue())

    def test_missing_ofox_inputs_report_signup_and_charge_flag(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = mpt_agent.report_missing_config(
                "deepseek",
                ["ofox_api_key", "confirm_ofox_charge"],
            )

        text = output.getvalue()
        self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
        self.assertIn(f"OFOX_API_KEY_URL={mpt_agent.OFOX_API_KEY_URL}", text)
        self.assertIn(
            "OFOX_CHARGE_CONFIRMATION_REQUIRED=--confirm-ofox-charge", text
        )
        self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", text)

    def test_wavespeed_source_requires_its_own_key_and_charge_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_text = MINIMAL_CONFIG.replace(
                'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
            ).replace(
                "pexels_api_keys = []",
                "pexels_api_keys = []\nwavespeed_api_keys = []",
            )
            config_path.write_text(config_text, encoding="utf-8")

            with patch.dict(os.environ, {}, clear=True):
                _, missing = mpt_agent.missing_config(
                    config_path, ["--video-source", "wavespeed"]
                )
            self.assertEqual(
                missing, ["wavespeed_api_keys", "confirm_wavespeed_charge"]
            )

            config_path.write_text(
                config_text.replace(
                    "wavespeed_api_keys = []", 'wavespeed_api_keys = ["configured"]'
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                _, confirmed_missing = mpt_agent.missing_config(
                    config_path,
                    ["--video-source", "wavespeed", "--confirm-wavespeed-charge"],
                )
            self.assertEqual(confirmed_missing, [])

    def test_missing_wavespeed_inputs_report_the_charge_flag(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = mpt_agent.report_missing_config(
                "moonshot",
                ["wavespeed_api_keys", "confirm_wavespeed_charge"],
            )

        text = output.getvalue()
        self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
        self.assertIn(
            "WAVESPEED_CHARGE_CONFIRMATION_REQUIRED=--confirm-wavespeed-charge",
            text,
        )
        self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", text)

    def test_pixelrouter_requires_key_and_charge_confirmation(self):
        args = ["--video-source", "pixelrouter"]
        flag = "--confirm-pixelrouter-charge"
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(os.environ, {}, clear=True):
            path = Path(temp_dir) / "config.toml"
            config = MINIMAL_CONFIG.replace('moonshot_api_key = ""', 'moonshot_api_key = "configured"')
            path.write_text(config, encoding="utf-8")
            _, missing = mpt_agent.missing_config(path, args)
            self.assertEqual(missing, ["pixelrouter_api_key", "confirm_pixelrouter_charge"])
            output = io.StringIO()
            with redirect_stdout(output):
                code = mpt_agent.report_missing_config("moonshot", missing)
            self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
            self.assertIn(f"PIXELROUTER_CHARGE_CONFIRMATION_REQUIRED={flag}", output.getvalue())
            os.environ["PIXELROUTER_API_KEY"] = "configured"
            self.assertEqual(mpt_agent.missing_config(path, args)[1], ["confirm_pixelrouter_charge"])
            self.assertEqual(mpt_agent.missing_config(path, [*args, flag])[1], [])
            del os.environ["PIXELROUTER_API_KEY"]
            path.write_text(config + '\npixelrouter_api_key = "configured"\n', encoding="utf-8")
            self.assertEqual(mpt_agent.missing_config(path, [*args, flag])[1], [])

    def test_martllm_requires_key_and_charge_confirmation(self):
        args = ["--video-source", "martllm"]
        flag = "--confirm-martllm-charge"
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(os.environ, {}, clear=True):
            path = Path(temp_dir) / "config.toml"
            config = MINIMAL_CONFIG.replace('moonshot_api_key = ""', 'moonshot_api_key = "configured"')
            path.write_text(config, encoding="utf-8")
            _, missing = mpt_agent.missing_config(path, args)
            self.assertEqual(missing, ["martllm_api_key", "confirm_martllm_charge"])
            output = io.StringIO()
            with redirect_stdout(output):
                code = mpt_agent.report_missing_config("moonshot", missing)
            self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
            self.assertIn(f"MARTLLM_CHARGE_CONFIRMATION_REQUIRED={flag}", output.getvalue())
            os.environ["MARTLLM_API_KEY"] = "configured"
            self.assertEqual(mpt_agent.missing_config(path, args)[1], ["confirm_martllm_charge"])
            self.assertEqual(mpt_agent.missing_config(path, [*args, flag])[1], [])
            del os.environ["MARTLLM_API_KEY"]
            path.write_text(config + '\nmartllm_api_key = "configured"\n', encoding="utf-8")
            self.assertEqual(mpt_agent.missing_config(path, [*args, flag])[1], [])

    def test_loopling_requires_key_and_charge_confirmation(self):
        args = ["--video-source", "loopling"]
        flag = "--confirm-loopling-charge"
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(os.environ, {}, clear=True):
            path = Path(temp_dir) / "config.toml"
            config = MINIMAL_CONFIG.replace('moonshot_api_key = ""', 'moonshot_api_key = "configured"')
            path.write_text(config, encoding="utf-8")
            _, missing = mpt_agent.missing_config(path, args)
            self.assertEqual(missing, ["loopling_api_key", "confirm_loopling_charge"])
            output = io.StringIO()
            with redirect_stdout(output):
                code = mpt_agent.report_missing_config("moonshot", missing)
            self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
            self.assertIn("LOOPLING_API_KEY_ENV=MPT_LOOPLING_API_KEY", output.getvalue())
            self.assertIn(f"LOOPLING_CHARGE_CONFIRMATION_REQUIRED={flag}", output.getvalue())
            os.environ["LOOPLING_API_KEY"] = "configured"
            self.assertEqual(mpt_agent.missing_config(path, args)[1], ["confirm_loopling_charge"])
            self.assertEqual(mpt_agent.missing_config(path, [*args, flag])[1], [])
            del os.environ["LOOPLING_API_KEY"]
            path.write_text(config + '\nloopling_api_key = "configured"\n', encoding="utf-8")
            self.assertEqual(mpt_agent.missing_config(path, [*args, flag])[1], [])

    def test_flatkey_video_requires_key_and_charge_confirmation(self):
        args = ["--video-source", "flatkey"]
        flag = "--confirm-flatkey-charge"
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(os.environ, {}, clear=True):
            path = Path(temp_dir) / "config.toml"
            config = MINIMAL_CONFIG.replace('moonshot_api_key = ""', 'moonshot_api_key = "configured"')
            path.write_text(config, encoding="utf-8")
            _, missing = mpt_agent.missing_config(path, args)
            self.assertEqual(missing, ["flatkey_video_api_key", "confirm_flatkey_charge"])
            output = io.StringIO()
            with redirect_stdout(output):
                code = mpt_agent.report_missing_config("moonshot", missing)
            self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
            self.assertIn("FLATKEY_VIDEO_API_KEY_ENV=MPT_FLATKEY_VIDEO_API_KEY", output.getvalue())
            self.assertIn(f"FLATKEY_CHARGE_CONFIRMATION_REQUIRED={flag}", output.getvalue())
            self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", output.getvalue())
            os.environ["FLATKEY_API_KEY"] = "configured"
            self.assertEqual(mpt_agent.missing_config(path, args)[1], ["confirm_flatkey_charge"])
            self.assertEqual(mpt_agent.missing_config(path, [*args, flag])[1], [])
            del os.environ["FLATKEY_API_KEY"]
            # The key of the video source, and the key of the script models it falls back to.
            for name in ("flatkey_video_api_key", "flatkey_api_key"):
                path.write_text(config + f'\n{name} = "configured"\n', encoding="utf-8")
                self.assertEqual(mpt_agent.missing_config(path, [*args, flag])[1], [])

    def test_supported_sources_match_the_cli_video_source_list(self):
        """独立 helper 的来源白名单必须与 CLI 使用的注册集合一致。"""
        self.assertEqual(set(mpt_agent.SUPPORTED_SOURCES), set(CLI_VIDEO_SOURCES))

    def test_seedance_source_requires_key_and_explicit_charge_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )

            _, missing = mpt_agent.missing_config(
                config_path, ["--video-source", "volcengine_seedance"]
            )
            self.assertEqual(
                missing,
                ["volcengine_seedance_api_key", "confirm_seedance_charge"],
            )

            config_path.write_text(
                config_path.read_text(encoding="utf-8").replace(
                    'volcengine_seedance_api_key = ""',
                    'volcengine_seedance_api_key = "configured"',
                ),
                encoding="utf-8",
            )
            _, confirmed_missing = mpt_agent.missing_config(
                config_path,
                [
                    "--video-source",
                    "volcengine_seedance",
                    "--confirm-seedance-charge",
                ],
            )
            self.assertEqual(confirmed_missing, [])

    def test_seedance_source_accepts_the_official_specific_environment_key(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )

            with patch.dict(
                os.environ,
                {"VOLCENGINE_ARK_API_KEY": "environment-ark-key"},
                clear=True,
            ):
                _, missing = mpt_agent.missing_config(
                    config_path,
                    [
                        "--video-source",
                        "volcengine_seedance",
                        "--confirm-seedance-charge",
                    ],
                )

            self.assertEqual(missing, [])

    def test_metaso_source_requires_its_own_key_and_charge_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )

            _, missing = mpt_agent.missing_config(
                config_path, ["--video-source", "metaso_minimax"]
            )
            self.assertEqual(
                missing,
                ["metaso_minimax_api_key", "confirm_metaso_minimax_charge"],
            )

            with patch.dict(
                os.environ,
                {"METASO_MINIMAX_API_KEY": "environment-metaso-key"},
                clear=True,
            ):
                _, confirmed_missing = mpt_agent.missing_config(
                    config_path,
                    [
                        "--video-source",
                        "metaso_minimax",
                        "--confirm-metaso-minimax-charge",
                    ],
                )
            self.assertEqual(confirmed_missing, [])

    def test_muapi_source_requires_its_own_key_and_charge_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )

            with patch.dict(os.environ, {}, clear=True):
                _, missing = mpt_agent.missing_config(
                    config_path, ["--video-source", "muapi"]
                )
            self.assertEqual(missing, ["muapi_api_key", "confirm_muapi_charge"])

            config_path.write_text(
                config_path.read_text(encoding="utf-8").replace(
                    'muapi_api_key = ""', 'muapi_api_key = "configured"'
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                _, confirmed_missing = mpt_agent.missing_config(
                    config_path,
                    ["--video-source", "muapi", "--confirm-muapi-charge"],
                )
            self.assertEqual(confirmed_missing, [])

    def test_muapi_source_accepts_provider_environment_key(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {"MUAPI_API_KEY": "environment-muapi-key"},
                clear=True,
            ):
                _, missing = mpt_agent.missing_config(
                    config_path,
                    ["--video-source", "muapi", "--confirm-muapi-charge"],
                )
            self.assertEqual(missing, [])

    def test_useapi_source_requires_its_own_token_and_charge_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )

            with patch.dict(os.environ, {}, clear=True):
                _, missing = mpt_agent.missing_config(
                    config_path, ["--video-source", "useapi"]
                )
            self.assertEqual(missing, ["useapi_api_token", "confirm_useapi_charge"])

            config_path.write_text(
                config_path.read_text(encoding="utf-8").replace(
                    'useapi_api_token = ""', 'useapi_api_token = "configured"'
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                _, confirmed_missing = mpt_agent.missing_config(
                    config_path,
                    ["--video-source", "useapi", "--confirm-useapi-charge"],
                )
            self.assertEqual(confirmed_missing, [])

    def test_useapi_image_source_requires_the_shared_token_only(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                _, missing = mpt_agent.missing_config(
                    config_path, ["--video-source", "useapi_image"]
                )
            self.assertEqual(missing, ["useapi_api_token"])
            with patch.dict(os.environ, {"USEAPI_TOKEN": "env-token"}, clear=True):
                _, missing = mpt_agent.missing_config(
                    config_path, ["--video-source", "useapi_image"]
                )
            self.assertEqual(missing, [])

    def test_useapi_kling_image_model_requires_charge_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ).replace(
                    'useapi_api_token = ""',
                    'useapi_api_token = "configured"\n'
                    'useapi_image_model = "kling-omni-image-v3"',
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                _, missing = mpt_agent.missing_config(
                    config_path, ["--video-source", "useapi_image"]
                )
                self.assertEqual(missing, ["confirm_useapi_charge"])
                _, missing = mpt_agent.missing_config(
                    config_path,
                    ["--video-source", "useapi_image", "--confirm-useapi-charge"],
                )
                self.assertEqual(missing, [])

    def test_paid_useapi_audio_requires_charge_confirmation(self):
        music = ["--bgm-type", "useapi"]
        paid_voice = ["--voice-name", "useapi-vids:Holt"]
        free_music = 'useapi_music_model = "acemusic:ace-step-1.5-xl"\n'
        cases = (
            (paid_voice, "", True),
            (["--voice-name=useapi-minimax:1"], "", True),
            (["--voice-name", "useapi-mureka:1", "--stop-at", "audio"], "", True),
            (music, "", True),
            ([*paid_voice, *music], free_music, True),
            (["--voice-name", "useapi-kling:voice_1"], "", False),
            (music, free_music, False),
            ([*music, "--bgm-volume", "0"], "", False),
            ([*music, "--stop-at", "audio"], "", False),
            ([*paid_voice, "--stop-at", "script"], "", False),
            ([*paid_voice, "--custom-audio-file", "voice.mp3"], "", False),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            for cli_args, extra_config, needs_confirmation in cases:
                with self.subTest(cli_args=cli_args, extra_config=extra_config):
                    config_path.write_text(
                        MINIMAL_CONFIG.replace(
                            'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                        )
                        .replace("pexels_api_keys = []", 'pexels_api_keys = ["key"]')
                        .replace(
                            'useapi_api_token = ""', 'useapi_api_token = "configured"'
                        )
                        + extra_config,
                        encoding="utf-8",
                    )
                    _, missing = mpt_agent.missing_config(config_path, cli_args)
                    self.assertEqual(
                        missing,
                        ["confirm_useapi_charge"] if needs_confirmation else [],
                    )
                    _, missing = mpt_agent.missing_config(
                        config_path, [*cli_args, "--confirm-useapi-charge"]
                    )
                    self.assertEqual(missing, [])

    def test_free_useapi_audio_matches_the_application(self):
        # The helper runs without application dependencies, so it keeps a copy.
        from app.services import useapi_audio_billing

        self.assertEqual(
            {prefix.rstrip(":") for prefix in mpt_agent.USEAPI_VOICE_PREFIXES},
            set(useapi_audio_billing.VOICE_LABELS),
        )
        self.assertEqual(
            {prefix.rstrip(":") for prefix in mpt_agent.USEAPI_FREE_VOICE_PREFIXES},
            useapi_audio_billing.FREE_VOICE_PROVIDERS,
        )
        self.assertEqual(
            mpt_agent.USEAPI_FREE_MUSIC_MODELS, useapi_audio_billing.FREE_MUSIC_MODELS
        )

    def test_clipcloud_image_source_requires_key_and_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                _, missing = mpt_agent.missing_config(
                    config_path, ["--video-source", "clipcloud_image"]
                )
            self.assertEqual(
                missing, ["clipcloud_api_key", "confirm_clipcloud_charge"]
            )
            with patch.dict(os.environ, {"CLIPCLOUD_API_KEY": "env-key"}, clear=True):
                _, missing = mpt_agent.missing_config(
                    config_path,
                    ["--video-source", "clipcloud_image", "--confirm-clipcloud-charge"],
                )
            self.assertEqual(missing, [])

    def test_useapi_source_accepts_provider_environment_token(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'moonshot_api_key = ""', 'moonshot_api_key = "configured"'
                ),
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {"USEAPI_TOKEN": "environment-useapi-token"},
                clear=True,
            ):
                _, missing = mpt_agent.missing_config(
                    config_path,
                    ["--video-source", "useapi", "--confirm-useapi-charge"],
                )
            self.assertEqual(missing, [])

    def test_infistar_source_uses_video_credentials_and_charge_confirmation(self):
        """预检与实际视频服务使用相同凭据，不能误用 Infistar 大模型 Key。"""
        from app.services import infistar_video

        cases = (
            ("", "", False, ["infistar_video_api_key", "confirm_infistar_charge"]),
            ("", "", True, ["infistar_video_api_key"]),
            ("video-key", "", False, ["confirm_infistar_charge"]),
            ("video-key", "", True, []),
            ("", "environment-video-key", True, []),
            ("  ", "environment-video-key", True, []),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            for key, environment_key, confirmed, expected in cases:
                settings = {
                    "llm_provider": "ollama",
                    "infistar_api_key": "llm-only-key",
                    "infistar_video_api_key": key,
                }
                config_path.write_text(
                    "[app]\n" + "\n".join(
                        f"{field} = {json.dumps(value)}"
                        for field, value in settings.items()
                    ),
                    encoding="utf-8",
                )
                args = ["--video-source", "infistar"]
                if confirmed:
                    args.append("--confirm-infistar-charge")
                with (
                    self.subTest(key=key, environment_key=environment_key, confirmed=confirmed),
                    patch.dict(os.environ, {"INFISTAR_VIDEO_API_KEY": environment_key}, clear=True),
                ):
                    provider, missing = mpt_agent.missing_config(config_path, args)
                    self.assertEqual(provider, "ollama")
                    self.assertEqual(missing, expected)
                    self.assertEqual(
                        "infistar_video_api_key" not in missing,
                        infistar_video.is_enabled(settings),
                    )

    def test_infistar_environment_key_is_written_without_leaking_to_output(self):
        """Agent 专用环境变量应写入独立视频配置，日志不能包含密钥。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(MINIMAL_CONFIG, encoding="utf-8")
            secret = "secret-infistar-video-key"
            output = io.StringIO()
            with (
                patch.dict(os.environ, {"MPT_INFISTAR_VIDEO_API_KEY": secret}, clear=True),
                redirect_stdout(output),
            ):
                mpt_agent.apply_environment_config(config_path)
            self.assertEqual(
                mpt_agent._plain_config_value(config_path.read_text(), "infistar_video_api_key"),
                secret,
            )
            self.assertNotIn(secret, output.getvalue())
            self.assertIn("infistar_video_api_key", output.getvalue())

    def test_missing_infistar_inputs_report_video_key_and_charge_flag(self):
        """只缺视频接入信息时，不应误提示更换大模型 Provider。"""
        output = io.StringIO()
        with redirect_stdout(output):
            code = mpt_agent.report_missing_config(
                "ollama", ["infistar_video_api_key", "confirm_infistar_charge"]
            )
        text = output.getvalue()
        self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
        self.assertIn("INFISTAR_VIDEO_API_KEY_URL=https://infistar.cc/keys", text)
        self.assertIn("INFISTAR_VIDEO_API_KEY_ENV=MPT_INFISTAR_VIDEO_API_KEY", text)
        self.assertIn(
            "INFISTAR_CHARGE_CONFIRMATION_REQUIRED=--confirm-infistar-charge", text
        )
        self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", text)

    def test_jalapeno_source_uses_same_shared_or_independent_key_as_runtime(self):
        from app.services import jalapeno_video

        cases = (
            ("ollama", "", "", "", False, ["jalapeno_video_api_key", "confirm_jalapeno_charge"]),
            ("openai", "video", "", "", True, []),
            ("openai", "", "environment", "", True, []),
            ("openai", "", "", "shared", True, []),
            ("jalapeno", "", "", "", True, ["jalapeno_api_key"]),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            for provider, dedicated, environment, shared, confirmed, expected in cases:
                settings = {
                    "llm_provider": provider,
                    "openai_api_key": "unrelated",
                    "jalapeno_api_key": shared,
                    "jalapeno_video_api_key": dedicated,
                }
                path.write_text("[app]\n" + "\n".join(
                    f"{name} = {json.dumps(value)}" for name, value in settings.items()
                ), encoding="utf-8")
                args = ["--video-source", "jalapeno"]
                if confirmed:
                    args.append("--confirm-jalapeno-charge")
                with (
                    self.subTest(provider=provider, dedicated=dedicated, environment=environment, shared=shared),
                    patch.dict(os.environ, {"JALAPENO_VIDEO_API_KEY": environment}, clear=True),
                ):
                    self.assertEqual(mpt_agent.missing_config(path, args), (provider, expected))
                    self.assertEqual(jalapeno_video.is_enabled(settings), bool(dedicated or environment or shared))

    def test_jalapeno_environment_key_and_missing_input_report(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_text(MINIMAL_CONFIG, encoding="utf-8")
            output = io.StringIO()
            secret = "secret-jalapeno-test-key"
            with (
                patch.dict(os.environ, {"MPT_JALAPENO_VIDEO_API_KEY": secret}, clear=True),
                redirect_stdout(output),
            ):
                mpt_agent.apply_environment_config(path)
                code = mpt_agent.report_missing_config(
                    "ollama", ["jalapeno_video_api_key", "confirm_jalapeno_charge"]
                )
            self.assertEqual(mpt_agent._plain_config_value(path.read_text(), "jalapeno_video_api_key"), secret)
            self.assertNotIn(secret, output.getvalue())
            self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
            self.assertIn("JALAPENO_API_KEY_URL=https://www.jalapeno-cloud.ai/MoneyPrinterTurbo", output.getvalue())
            self.assertIn("JALAPENO_VIDEO_API_KEY_ENV=MPT_JALAPENO_VIDEO_API_KEY", output.getvalue())
            self.assertIn("JALAPENO_CHARGE_CONFIRMATION_REQUIRED=--confirm-jalapeno-charge", output.getvalue())
            self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", output.getvalue())

    def test_existing_provider_key_is_reused_without_asking_user(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            secret = "already-configured-deepseek-key"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'deepseek_api_key = ""', f'deepseek_api_key = "{secret}"'
                ).replace("pexels_api_keys = []", 'pexels_api_keys = ["key"]'),
                encoding="utf-8",
            )
            output = io.StringIO()

            with redirect_stdout(output):
                provider = mpt_agent.reuse_existing_llm_provider(config_path)
            _, missing = mpt_agent.missing_config(config_path, [])

            self.assertEqual(provider, "deepseek")
            self.assertEqual(missing, [])
            self.assertIn(
                'llm_provider = "deepseek"',
                config_path.read_text(encoding="utf-8"),
            )
            self.assertNotIn(secret, output.getvalue())

    def test_keyless_providers_stay_aligned_with_the_provider_registry(self):
        """辅助脚本的无 Key 集合必须与 Provider 注册表保持一致。"""
        registry_keyless = {
            provider.provider_id
            for provider in LLM_PROVIDER_REGISTRY
            if not provider.requires_api_key
        }

        self.assertEqual(mpt_agent.KEYLESS_LLM_PROVIDERS, registry_keyless)

    def test_claude_code_subscription_provider_needs_no_api_key(self):
        """
        Claude Code 走本机订阅，辅助脚本不能再要求一把并不存在的 API Key。
        """
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'llm_provider = "moonshot"', 'llm_provider = "claude_code"'
                ).replace(
                    'deepseek_api_key = ""',
                    'deepseek_api_key = "already-configured-key"',
                ).replace("pexels_api_keys = []", 'pexels_api_keys = ["pexels-key"]'),
                encoding="utf-8",
            )
            output = io.StringIO()

            with redirect_stdout(output):
                provider = mpt_agent.reuse_existing_llm_provider(config_path)
            active_provider, missing = mpt_agent.missing_config(config_path, [])

            # 即使别的 Provider 已经配置了 Key，也不能悄悄把订阅用户切走。
            self.assertEqual(provider, "claude_code")
            self.assertEqual(active_provider, "claude_code")
            self.assertEqual(missing, [])
            self.assertIn(
                'llm_provider = "claude_code"',
                config_path.read_text(encoding="utf-8"),
            )

    def test_codex_subscription_provider_needs_no_api_key(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'llm_provider = "moonshot"', 'llm_provider = "openai_codex"'
                ).replace(
                    'deepseek_api_key = ""', 'deepseek_api_key = "other-provider-key"'
                ).replace("pexels_api_keys = []", 'pexels_api_keys = ["pexels-key"]')
                + 'openai_codex_model_name = "selected-model"\n',
                encoding="utf-8",
            )
            with redirect_stdout(io.StringIO()):
                provider = mpt_agent.reuse_existing_llm_provider(config_path)
            active, missing = mpt_agent.missing_config(config_path, [])
            self.assertEqual(provider, "openai_codex")
            self.assertEqual(active, "openai_codex")
            self.assertEqual(missing, [])

    def test_kimi_code_signed_in_provider_needs_no_api_key(self):
        """
        Kimi Code 走 OAuth 订阅凭证，已登录时辅助脚本不能要求 API Key，
        也不能把订阅用户切到别的 Provider。
        """
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'llm_provider = "moonshot"', 'llm_provider = "kimi_code"'
                ).replace(
                    'deepseek_api_key = ""',
                    'deepseek_api_key = "already-configured-key"',
                ).replace(
                    "pexels_api_keys = []", 'pexels_api_keys = ["pexels-key"]'
                )
                + 'kimi_code_refresh_token = "rt-1"\n',
                encoding="utf-8",
            )
            output = io.StringIO()

            with redirect_stdout(output):
                provider = mpt_agent.reuse_existing_llm_provider(config_path)
            active_provider, missing = mpt_agent.missing_config(config_path, [])

            self.assertEqual(provider, "kimi_code")
            self.assertEqual(active_provider, "kimi_code")
            self.assertEqual(missing, [])

    def test_kimi_code_without_sign_in_reports_sign_in_not_api_key(self):
        """未登录的 Kimi Code 缺的是登录动作；脚本应报告 sign-in 而非 API Key。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'llm_provider = "moonshot"', 'llm_provider = "kimi_code"'
                ).replace(
                    'deepseek_api_key = ""',
                    'deepseek_api_key = "already-configured-key"',
                ).replace(
                    "pexels_api_keys = []", 'pexels_api_keys = ["pexels-key"]'
                ),
                encoding="utf-8",
            )

            active_provider, missing = mpt_agent.missing_config(config_path, [])
            output = io.StringIO()
            with redirect_stdout(output):
                mpt_agent.report_missing_config(active_provider, missing)

            self.assertEqual(active_provider, "kimi_code")
            self.assertEqual(missing, ["kimi_code_sign_in"])
            self.assertNotIn("kimi_code_api_key", output.getvalue())
            self.assertIn("KIMI_CODE_SIGN_IN_REQUIRED", output.getvalue())

    def test_only_missing_pexels_key_does_not_ask_for_llm_again(self):
        output = io.StringIO()

        with redirect_stdout(output):
            code = mpt_agent.report_missing_config(
                "deepseek", ["pexels_api_keys"]
            )

        text = output.getvalue()
        self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
        self.assertIn(f"PEXELS_API_KEY_URL={mpt_agent.PEXELS_API_KEY_URL}", text)
        self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", text)

    def test_missing_seedance_inputs_report_ark_signup_and_charge_flag(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = mpt_agent.report_missing_config(
                "deepseek",
                ["volcengine_seedance_api_key", "confirm_seedance_charge"],
            )

        text = output.getvalue()
        self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
        self.assertIn(
            f"VOLCENGINE_ARK_API_KEY_URL={mpt_agent.VOLCENGINE_ARK_API_KEY_URL}",
            text,
        )
        self.assertIn(
            "SEEDANCE_CHARGE_CONFIRMATION_REQUIRED=--confirm-seedance-charge",
            text,
        )
        self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", text)

    def test_missing_metaso_inputs_report_key_environment_and_charge_flag(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = mpt_agent.report_missing_config(
                "deepseek",
                ["metaso_minimax_api_key", "confirm_metaso_minimax_charge"],
            )

        text = output.getvalue()
        self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
        self.assertIn(
            "METASO_MINIMAX_API_KEY_ENV=MPT_METASO_MINIMAX_API_KEY", text
        )
        self.assertIn(
            "METASO_MINIMAX_CHARGE_CONFIRMATION_REQUIRED="
            "--confirm-metaso-minimax-charge",
            text,
        )
        self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", text)

    def test_missing_muapi_inputs_report_key_environment_and_charge_flag(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = mpt_agent.report_missing_config(
                "deepseek", ["muapi_api_key", "confirm_muapi_charge"]
            )

        text = output.getvalue()
        self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
        self.assertIn(f"MUAPI_API_KEY_URL={mpt_agent.MUAPI_API_KEY_URL}", text)
        self.assertIn("MUAPI_API_KEY_ENV=MPT_MUAPI_API_KEY", text)
        self.assertIn(
            "MUAPI_CHARGE_CONFIRMATION_REQUIRED=--confirm-muapi-charge", text
        )
        self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", text)

    def test_missing_useapi_inputs_report_token_environment_and_charge_flag(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = mpt_agent.report_missing_config(
                "deepseek", ["useapi_api_token", "confirm_useapi_charge"]
            )

        text = output.getvalue()
        self.assertEqual(code, mpt_agent.NEEDS_INPUT_EXIT_CODE)
        self.assertIn(f"USEAPI_TOKEN_URL={mpt_agent.USEAPI_TOKEN_URL}", text)
        self.assertIn("utm_source=moneyprinterturbo", mpt_agent.USEAPI_TOKEN_URL)
        self.assertIn("USEAPI_TOKEN_ENV=MPT_USEAPI_TOKEN", text)
        self.assertIn(
            "USEAPI_CHARGE_CONFIRMATION_REQUIRED=--confirm-useapi-charge", text
        )
        self.assertNotIn("LLM_PROVIDER_OPTIONS_BEGIN", text)

    def test_custom_openai_compatible_provider_requires_connection_details(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    'llm_provider = "moonshot"', 'llm_provider = "oneapi"'
                ).replace('oneapi_api_key = ""', 'oneapi_api_key = "key"'),
                encoding="utf-8",
            )

            provider, missing = mpt_agent.missing_config(config_path, [])
            output = io.StringIO()
            with redirect_stdout(output):
                mpt_agent.report_missing_config(provider, missing)

            self.assertEqual(provider, "oneapi")
            self.assertEqual(
                missing,
                ["oneapi_base_url", "oneapi_model_name", "pexels_api_keys"],
            )
            self.assertIn("OPENAI_COMPATIBLE_REQUIRED=", output.getvalue())

    def test_custom_openai_compatible_environment_is_mapped_to_oneapi(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(MINIMAL_CONFIG, encoding="utf-8")

            with patch.dict(
                os.environ,
                {
                    "MPT_LLM_PROVIDER": "openai_compatible",
                    "MPT_LLM_API_KEY": "custom-key",
                    "MPT_LLM_BASE_URL": "https://llm.example.com/v1",
                    "MPT_LLM_MODEL_NAME": "example-model",
                },
                clear=True,
            ):
                mpt_agent.apply_environment_config(config_path)

            config = config_path.read_text(encoding="utf-8")
            self.assertIn('llm_provider = "oneapi"', config)
            self.assertIn('oneapi_api_key = "custom-key"', config)
            self.assertIn(
                'oneapi_base_url = "https://llm.example.com/v1"', config
            )
            self.assertIn('oneapi_model_name = "example-model"', config)

    def test_zip_extraction_rejects_parent_directory_escape(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = Path(temp_dir) / "unsafe.zip"
            destination = Path(temp_dir) / "extract"
            destination.mkdir()
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("../outside.txt", "unsafe")

            with zipfile.ZipFile(archive_path) as archive, self.assertRaises(
                mpt_agent.SkillError
            ):
                mpt_agent._safe_extract(archive, destination)

    def test_pexels_validation_filters_rejected_keys_without_logging_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            bad_key = "rejected-secret-key"
            good_key = "valid-secret-key"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    "pexels_api_keys = []",
                    f'pexels_api_keys = ["{bad_key}", "{good_key}"]',
                ),
                encoding="utf-8",
            )
            output = io.StringIO()

            def validate(request, timeout):
                self.assertEqual(
                    request.full_url, mpt_agent.PEXELS_VALIDATION_URL
                )
                if request.get_header("Authorization") == bad_key:
                    raise mpt_agent.urllib.error.HTTPError(
                        request.full_url, 401, "Unauthorized", None, None
                    )
                return self.FakeHttpResponse()

            with patch.object(
                mpt_agent.urllib.request, "urlopen", side_effect=validate
            ), redirect_stdout(output):
                valid = mpt_agent.validate_pexels_config(config_path, [])

            config = config_path.read_text(encoding="utf-8")
            self.assertTrue(valid)
            self.assertNotIn(bad_key, config)
            self.assertIn(good_key, config)
            self.assertNotIn(bad_key, output.getvalue())
            self.assertNotIn(good_key, output.getvalue())

    def test_pexels_validation_requests_new_key_when_all_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                MINIMAL_CONFIG.replace(
                    "pexels_api_keys = []", 'pexels_api_keys = ["bad-key"]'
                ),
                encoding="utf-8",
            )
            error = mpt_agent.urllib.error.HTTPError(
                mpt_agent.PEXELS_VALIDATION_URL,
                403,
                "Forbidden",
                None,
                None,
            )

            with patch.object(
                mpt_agent.urllib.request, "urlopen", side_effect=error
            ):
                valid = mpt_agent.validate_pexels_config(config_path, [])

            self.assertFalse(valid)

    def test_runtime_home_config_uses_cli_working_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "config.example.toml").write_text('[app]\nllm_provider = "ollama"\n', encoding="utf-8")
            with patch.dict(os.environ, {"MPT_HOME": "relative-runtime"}):
                config_path = mpt_agent.ensure_config(root)
                # macOS 的临时目录可能经 /var 指向 /private/var，比较规范路径。
                self.assertEqual(config_path, (root / "relative-runtime" / "config.toml").resolve())
                config_path.write_text('[app]\nllm_provider = "existing"\n', encoding="utf-8")
                self.assertEqual(mpt_agent.ensure_config(root).read_text(encoding="utf-8"), '[app]\nllm_provider = "existing"\n')
            self.assertFalse((root / "config.toml").exists())

    def test_generation_uses_runtime_home_for_output(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_id = "12345678-1234-1234-1234-123456789abc"
            def finish_cli(command, **kwargs):
                task_dir = root / "relative-runtime" / "storage" / "tasks" / task_id
                task_dir.mkdir(parents=True)
                (task_dir / "final-1.mp4").write_bytes(b"video")
                return SimpleNamespace(returncode=0)
            with (
                patch.dict(os.environ, {"MPT_HOME": "relative-runtime"}),
                patch.object(mpt_agent.shutil, "which", return_value="uv"),
                patch.object(mpt_agent, "run_checked"),
                patch.object(mpt_agent.uuid, "uuid4", return_value=task_id),
                patch.object(mpt_agent.subprocess, "run", side_effect=finish_cli),
            ):
                result = mpt_agent.generate_video(root, "topic", [])
                videos, task_dir, _, manifest = result[:4]
            self.assertEqual(task_dir, (root / "relative-runtime" / "storage" / "tasks" / task_id).resolve())
            self.assertEqual(json.loads(manifest.read_text(encoding="utf-8"))["video_files"], [str(videos[0])])

    def test_generation_returns_only_non_empty_final_video(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_id = "12345678-1234-1234-1234-123456789abc"

            def finish_cli(command, **kwargs):
                task_dir = root / "storage" / "tasks" / task_id
                task_dir.mkdir(parents=True)
                (task_dir / "final-1.mp4").write_bytes(b"video")
                return SimpleNamespace(returncode=0)

            with (
                # 本用例验证默认输出目录，不能继承开发机的运行目录覆盖。
                patch.dict(os.environ, {"MPT_HOME": ""}),
                patch.object(mpt_agent.shutil, "which", return_value="uv"),
                patch.object(mpt_agent, "run_checked"),
                patch.object(mpt_agent.uuid, "uuid4", return_value=task_id),
                patch.object(
                    mpt_agent.subprocess, "run", side_effect=finish_cli
                ) as run_mock,
            ):
                videos, task_dir, log_path, result_path = mpt_agent.generate_video(
                    root,
                    "测试主题",
                    ["--video-aspect", "16:9", "--stop-at", "script"],
                )

            self.assertEqual(videos, [(task_dir / "final-1.mp4").resolve()])
            self.assertTrue(log_path.name.startswith("run-"))
            result = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["video_files"], [str(videos[0])])
            command = run_mock.call_args.args[0]
            voice_index = command.index("--voice-name")
            self.assertEqual(
                command[voice_index + 1], mpt_agent.DEFAULT_VOICE_NAME
            )
            self.assertEqual(command[-2:], ["--stop-at", "video"])

    def test_generation_lists_numbered_finals_in_render_order(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_id = "12345678-1234-1234-1234-123456789abc"
            folder = root / "storage" / "tasks" / task_id
            folder.mkdir(parents=True)
            (folder / "final-11.mp4").touch()
            (folder / "final-12.mp4").mkdir()
            (folder / "final-preview.mp4").write_bytes(b"preview")

            with (
                patch.dict(os.environ, {"MPT_HOME": ""}),
                patch.object(mpt_agent.shutil, "which", return_value="uv"),
                patch.object(mpt_agent, "run_checked"),
                patch.object(mpt_agent.uuid, "uuid4", return_value=task_id),
                patch.object(
                    mpt_agent.subprocess, "run", return_value=SimpleNamespace(returncode=0)
                ),
            ):
                with self.assertRaisesRegex(mpt_agent.SkillError, "without a valid final MP4"):
                    mpt_agent.generate_video(root, "topic", [])
                failed = json.loads(mpt_agent.result_manifest_path(root).read_text(encoding="utf-8"))
                self.assertEqual(failed["status"], "failed")
                self.assertEqual(failed["video_files"], [])

                expected = [folder / f"final-{index}.mp4" for index in range(1, 11)]
                for video in reversed(expected):
                    video.write_bytes(b"video")
                videos, _, _, manifest = mpt_agent.generate_video(
                    root, "topic", ["--video-count", "10"]
                )

            self.assertEqual(videos, [path.resolve() for path in expected])
            result = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(result["video_files"], [str(path) for path in videos])

    def test_generation_failure_prints_original_model_error(self):
        """生成失败时保留模型原始错误，避免 Skill 层猜测供应商语义。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_id = "12345678-1234-1234-1234-123456789abc"
            model_error = "provider error: model is unavailable for this account"
            stderr = io.StringIO()

            def reject_model(command, **kwargs):
                kwargs["stdout"].write(model_error + "\n")
                return SimpleNamespace(returncode=1)

            with (
                patch.object(mpt_agent.shutil, "which", return_value="uv"),
                patch.object(mpt_agent, "run_checked"),
                patch.object(mpt_agent.uuid, "uuid4", return_value=task_id),
                patch.object(mpt_agent.subprocess, "run", side_effect=reject_model),
                redirect_stderr(stderr),
                self.assertRaises(mpt_agent.SkillError),
            ):
                mpt_agent.generate_video(root, "测试主题", [])

            self.assertIn(model_error, stderr.getvalue())
            result = json.loads(
                mpt_agent.result_manifest_path(root).read_text(encoding="utf-8")
            )
            self.assertEqual(result["status"], "failed")

    def test_successful_dependency_sync_does_not_print_package_list(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        result = SimpleNamespace(
            returncode=0,
            stdout="Installed package-a\nInstalled package-b\n",
        )

        with patch.object(
            mpt_agent.subprocess, "run", return_value=result
        ), redirect_stdout(stdout), redirect_stderr(stderr):
            mpt_agent.run_checked(["uv", "sync", "--frozen"], cwd=Path.cwd())

        self.assertNotIn("package-a", stdout.getvalue())
        self.assertNotIn("package-a", stderr.getvalue())

    def test_run_checked_decodes_piped_output_as_utf8(self):
        # run_checked pipes uv's output and re-decodes it with text=True. Without
        # an explicit encoding, that decode follows the host locale (cp936/cp1252),
        # so non-ASCII dependency errors reach the tail as mojibake. PR #1365 pinned
        # every other PIPE-decoding subprocess.run to UTF-8; derive the requirement
        # from the call so a future regression fails here instead of in the field.
        with patch.object(
            mpt_agent.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout=""),
        ) as run_mock:
            mpt_agent.run_checked(["uv", "sync", "--frozen"], cwd=Path.cwd())

        kwargs = run_mock.call_args.kwargs
        self.assertEqual(kwargs.get("stdout"), mpt_agent.subprocess.PIPE)
        self.assertTrue(kwargs.get("text"))
        self.assertEqual(
            kwargs.get("encoding"),
            "utf-8",
            "piped output must be decoded as UTF-8, not the host locale",
        )

    def test_dependency_sync_sets_default_lock_timeout_without_mutating_environment(self):
        """默认值只作用于安装子进程，其他环境变量保持原样。"""
        environment = {"UV_CACHE_DIR": "cache-fixture", "TOKEN": "private-fixture"}
        with (
            patch.dict(os.environ, environment, clear=True),
            patch.object(
                mpt_agent.subprocess, "run",
                return_value=SimpleNamespace(returncode=0, stdout=""),
            ) as run_mock,
            redirect_stdout(io.StringIO()),
        ):
            mpt_agent.run_checked(["uv", "sync", "--frozen"], cwd=Path.cwd())
            child_env = run_mock.call_args.kwargs["env"]
            self.assertEqual(child_env["UV_LOCK_TIMEOUT"], "1200")
            self.assertEqual(child_env["UV_CACHE_DIR"], "cache-fixture")
            self.assertEqual(child_env["TOKEN"], "private-fixture")
            self.assertEqual(dict(os.environ), environment)
            self.assertEqual(run_mock.call_args.args[0], ["uv", "sync", "--frozen"])

    def test_dependency_sync_preserves_explicit_lock_timeout(self):
        """用户自定义值包括空值或非法值，均交给 uv 自己校验。"""
        for value in ("600", "2400", "0", "", "invalid"):
            with (
                self.subTest(value=value),
                patch.dict(os.environ, {"UV_LOCK_TIMEOUT": value}, clear=True),
                patch.object(
                    mpt_agent.subprocess, "run",
                    return_value=SimpleNamespace(returncode=0, stdout=""),
                ) as run_mock,
                redirect_stdout(io.StringIO()),
            ):
                mpt_agent.run_checked(["uv", "sync", "--frozen"], cwd=Path.cwd())
                self.assertEqual(run_mock.call_args.kwargs["env"]["UV_LOCK_TIMEOUT"], value)
                self.assertEqual(os.environ["UV_LOCK_TIMEOUT"], value)

    def test_dependency_sync_passes_timeout_to_real_child_process(self):
        """不模拟 subprocess，真实验证默认值与用户覆盖能够传给子进程。"""
        for configured, expected in ((None, "1200"), ("2400", "2400")):
            with self.subTest(configured=configured), patch.dict(os.environ), redirect_stdout(io.StringIO()):
                os.environ.pop("UV_LOCK_TIMEOUT", None)
                if configured is not None:
                    os.environ["UV_LOCK_TIMEOUT"] = configured
                mpt_agent.run_checked(
                    [sys.executable, "-c", "import os,sys; assert os.environ['UV_LOCK_TIMEOUT'] == sys.argv[1]", expected],
                    cwd=Path.cwd(),
                )
                self.assertEqual(os.environ.get("UV_LOCK_TIMEOUT"), configured)

    def test_dependency_lock_timeout_has_actionable_hint_and_bounded_log_tail(self):
        """复用用户实际报错；匹配完整输出，但仍仅输出末尾 30 行。"""
        output = "Timeout (300s) when waiting for lock on pyarrow.lock\n"
        output += "\n".join(f"line-{index}" for index in range(35))
        stderr = io.StringIO()
        with (
            patch.object(
                mpt_agent.subprocess, "run",
                return_value=SimpleNamespace(returncode=1, stdout=output),
            ),
            redirect_stdout(io.StringIO()), redirect_stderr(stderr),
            self.assertRaisesRegex(mpt_agent.SkillError, "exit code 1"),
        ):
            mpt_agent.run_checked(["uv", "sync", "--frozen"], cwd=Path.cwd())
        text = stderr.getvalue()
        self.assertNotIn("line-0\n", text)
        self.assertNotIn("line-4\n", text)
        self.assertIn("line-5\n", text)
        self.assertIn("line-34\n", text)
        self.assertIn("Wait for other uv installs", text)
        self.assertIn("UV_LOCK_TIMEOUT", text)
        self.assertIn("uv 0.9.4", text)

    def test_dependency_errors_do_not_misreport_cache_lock_timeout(self):
        """网络超时、普通缓存错误和空输出不得被误诊为锁超时。"""
        for output in ("HTTP request timeout", "Could not acquire lock: permission denied", "", None):
            with (
                self.subTest(output=output),
                patch.object(
                    mpt_agent.subprocess, "run",
                    return_value=SimpleNamespace(returncode=2, stdout=output),
                ),
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as stderr,
                self.assertRaisesRegex(mpt_agent.SkillError, "exit code 2"),
            ):
                mpt_agent.run_checked(["uv", "sync", "--frozen"], cwd=Path.cwd())
            self.assertNotIn("UV_LOCK_TIMEOUT", stderr.getvalue())

    def test_dependency_lock_wait_alternative_wording_has_hint(self):
        """兼容不同 uv 版本使用的 timed out 表述。"""
        stderr = io.StringIO()
        with (
            patch.object(
                mpt_agent.subprocess, "run",
                return_value=SimpleNamespace(returncode=1, stdout="Timed out waiting for cache lock"),
            ),
            redirect_stdout(io.StringIO()), redirect_stderr(stderr),
            self.assertRaises(mpt_agent.SkillError),
        ):
            mpt_agent.run_checked(["uv", "sync", "--frozen"], cwd=Path.cwd())
        self.assertIn("UV_LOCK_TIMEOUT", stderr.getvalue())

    def test_explicit_voice_is_not_overridden(self):
        self.assertTrue(
            mpt_agent.has_cli_option(
                ["--voice-name", "en-US-JennyNeural-Female"], "--voice-name"
            )
        )
        self.assertTrue(
            mpt_agent.has_cli_option(
                ["--voice-name=en-US-JennyNeural-Female"], "--voice-name"
            )
        )


if __name__ == "__main__":
    unittest.main()
