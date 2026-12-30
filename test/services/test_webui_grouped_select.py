from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from app.config import config
from app.providers.tts import azure
from app.services import llm


ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"


class _GroupedSelectHarness:
    """只替换视频来源组件，保留页面中其它 Components v2 的真实实现。"""

    def __init__(self):
        self.selected = None
        self.calls = []
        self.other_calls = {}
        self.other_selections = {}
        self.open_llm_settings = False
        self.open_tts_settings = False
        self.voice_calls = {}
        self.voice_event = None
        self.declaration = None
        self._original_component = st.components.v2.component

    def declare(self, name, *args, **kwargs):
        # 新手引导等第三方组件同样使用 Components v2。透传这些声明可以避免
        # 测试桩改变页面其它功能，只控制本用例关心的视频来源选择结果。
        if name == "mpt_voice_select":
            def render_voice(**render_kwargs):
                self.voice_calls[render_kwargs["key"]] = render_kwargs
                event = self.voice_event
                self.voice_event = None
                return SimpleNamespace(choice=event)
            return render_voice
        if name != "mpt_grouped_select":
            return self._original_component(name, *args, **kwargs)

        self.declaration = kwargs

        def render(**render_kwargs):
            key = render_kwargs["key"]
            state_key = key.removesuffix("_component")
            if key.startswith("video_source_select_"):
                self.calls.append(render_kwargs)
                selection = self.selected
            else:
                self.other_calls[key] = render_kwargs
                selection = self.other_selections.get(key)
                if key.startswith("main_llm_provider_select_") and self.open_llm_settings:
                    self.open_llm_settings = False
                    render_kwargs["on_settings_change"]()
                    st.rerun()
                if key.startswith("tts_server_select_") and self.open_tts_settings:
                    self.open_tts_settings = False
                    render_kwargs["on_settings_change"]()
                    st.rerun()
            # AppTest 没有组件前端。模拟组件触发值，并重新执行页面以复现
            # 真实 Streamlit 回调先于页面渲染的顺序。
            previous = st.session_state[state_key]
            st.session_state[key] = {"selected": selection}
            render_kwargs["on_selected_change"]()
            if st.session_state[state_key] != previous:
                st.rerun()

        return render


@contextmanager
def _running_app(harness, *, saved_video_source="pexels", saved_tts_server="azure-tts-v1", **overrides):
    """在整个用例期间保持组件、配置和外部音色查询隔离。"""
    test_app_config = dict(
        config.app, video_source=saved_video_source, script_generation_backend="local"
    )
    test_app_config.update(overrides)
    test_ui_config = dict(config.ui, language="en", voice_mode="tts", tts_server=saved_tts_server)
    with (
        patch(
            "streamlit.components.v2.component",
            side_effect=harness.declare,
        ),
        patch.object(config, "app", test_app_config),
        patch.object(config, "ui", test_ui_config),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(
            azure,
            "get_all_azure_voices",
            return_value=["en-US-JennyNeural-Female", "en-US-GuyNeural-Male"],
        ),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.run()
        assert [str(item.value) for item in app.exception] == []
        yield app


def test_grouped_video_source_applies_first_change_and_allows_switching_back():
    """一次 change 事件就应更新业务状态，不能要求用户重复选择。"""
    harness = _GroupedSelectHarness()
    with _running_app(harness) as app:
        assert app.session_state["video_source_select_en"] == "pexels"
        assert harness.calls[-1]["data"]["value"] == "pexels"

        harness.selected = "pixabay"
        app.run()
        assert [str(item.value) for item in app.exception] == []
        assert app.session_state["video_source_select_en"] == "pixabay"
        # 最后一次渲染必须把新值回传给前端，否则组件仍可能被旧 data 覆盖。
        assert harness.calls[-1]["data"]["value"] == "pixabay"

        harness.selected = "pexels"
        app.run()
        assert [str(item.value) for item in app.exception] == []
        assert app.session_state["video_source_select_en"] == "pexels"
        assert harness.calls[-1]["data"]["value"] == "pexels"


def test_grouped_video_source_preserves_removed_provider_until_user_selects_replacement():
    harness = _GroupedSelectHarness()
    with _running_app(harness, saved_video_source="removed-provider") as app:
        key = "video_source_select_en"
        assert app.session_state[key] == config.app["video_source"] == "removed-provider"
        assert "unavailable" in harness.calls[-1]["data"]["selectionNote"]

        harness.selected = "unknown-provider"
        app.run()
        assert [str(item.value) for item in app.exception] == []
        assert app.session_state[key] == config.app["video_source"] == "removed-provider"

        harness.selected = "pixabay"
        app.run()
        assert app.session_state[key] == config.app["video_source"] == "pixabay"
        app.run()
        assert "removed-provider" not in {
            item["value"] for group in harness.calls[-1]["data"]["groups"]
            for item in group["options"]
        }


def test_removed_llm_and_tts_require_explicit_activation():
    harness = _GroupedSelectHarness()
    with _running_app(harness, llm_provider="removed-llm", saved_tts_server="removed-tts") as app:
        llm_key = "main_llm_provider_select_en_component"
        tts_key = "tts_server_select_en_component"
        assert config.app["llm_provider"] == "removed-llm"
        assert config.ui["tts_server"] == "removed-tts"
        for key, provider in ((llm_key, "removed-llm"), (tts_key, "removed-tts")):
            data = harness.other_calls[key]["data"]
            assert data["value"] == provider
            assert "unavailable" in data["selectionNote"]
        assert not harness.voice_calls

        app.text_area(key="video_subject").set_value("本地验收").run()
        app.button(key="generate_video_button").click().run()
        assert any(item.value == "No Voice Selected" for item in app.error)
        assert not app.exception

        harness.open_tts_settings = True
        app.run()
        app.button(key="provider_manager_activate_tts_azure-tts-v1").click().run()
        assert config.ui["tts_server"] == "azure-tts-v1"
        assert config.app["llm_provider"] == "removed-llm"

        harness.open_llm_settings = True
        app.run()
        app.button(key="provider_manager_activate_llm_moonshot").click().run()
        assert config.app["llm_provider"] == "moonshot"
        assert not app.exception


def test_openai_image_generation_reports_missing_configuration_before_submission():
    harness = _GroupedSelectHarness()
    with (
        _running_app(
            harness,
            saved_video_source="openai_image",
            openai_image_api_keys=[],
            openai_image_base_url="",
            openai_image_model="",
        ) as app,
        patch("app.services.webui_task.submit_generation") as submit,
    ):
        app.text_area(key="video_subject").set_value("本地验收").run()
        app.button(key="generate_video_button").click().run()
        assert not app.exception
        assert any("OpenAI" in item.value for item in app.error)
        submit.assert_not_called()


def test_aigei_regenerates_existing_english_keywords_only_on_request():
    harness = _GroupedSelectHarness()
    original_script = "通勤使用车载导航，医生查看 X 光片。"
    original_terms = "car navigation, medical imaging"
    regenerate_key = "aigei_regenerate_chinese_keywords"
    responses = [
        '["car navigation", "medical imaging"]',
        "Error: unavailable",
        '["car navigation", "医生查看X光片"]',
        '["车载导航", "医生查看X光片"]',
    ]
    with (
        _running_app(harness) as app,
        patch.object(llm, "generate_script", return_value=original_script),
        patch.object(llm, "_generate_response", side_effect=responses) as model,
    ):
        app.text_area(key="video_subject").set_value("生活中的人工智能").run()
        app.button(key="auto_generate_script").click().run()
        assert app.text_area(key="video_terms").value == original_terms
        assert all(button.key != regenerate_key for button in app.button)

        harness.selected = "aigei"
        app.run()
        assert app.text_area(key="video_terms").value == original_terms
        assert any(
            item.value.startswith("Current keywords are in English.")
            and "more relevant footage" in item.value
            for item in app.caption
        )
        assert model.call_count == 1

        app.button(key=regenerate_key).click().run()
        assert app.text_area(key="video_terms").value == original_terms
        assert any("generate" in item.value for item in app.error)

        app.button(key=regenerate_key).click().run()
        assert app.text_area(key="video_terms").value == "车载导航, 医生查看X光片"
        assert app.text_area(key="video_script").value == original_script
        assert all(button.key != regenerate_key for button in app.button)
        assert model.call_count == 4
        assert "reply with english search terms only" in model.call_args_list[0].args[0]
        assert "简体中文" in model.call_args.args[0]

        for terms in ("", "4K 以外", "AI ナビ", "123", "AI 医疗, car navigation"):
            app.text_area(key="video_terms").set_value(terms).run()
            assert all(button.key != regenerate_key for button in app.button)
        harness.selected = "pexels"
        app.run()
        assert app.text_area(key="video_terms").value == "AI 医疗, car navigation"
        assert model.call_count == 4
        assert not app.exception


def test_aigei_requires_narration_before_regenerating_keywords():
    harness = _GroupedSelectHarness()
    with (
        _running_app(harness, saved_video_source="aigei") as app,
        patch.object(llm, "_generate_response", return_value='["城市街景"]') as model,
    ):
        app.text_area(key="video_terms").set_value("city streets").run()
        app.text_area(key="video_script").set_value("[停顿: 2秒] (pause: 1s)").run()

        button = app.button(key="aigei_regenerate_chinese_keywords")
        if not button.disabled:
            button.click().run()

        assert app.text_area(key="video_terms").value == "city streets"
        assert not model.called
        assert button.disabled


def test_grouped_video_source_keeps_groups_and_accessible_label_binding():
    """组件数据应保持分组顺序，并为可见标签提供稳定控件 ID。"""
    harness = _GroupedSelectHarness()
    with _running_app(harness):
        data = harness.calls[-1]["data"]
        assert data["controlId"] == "video_source_select_en_control"
        assert [group["label"] for group in data["groups"]] == [
            "Stock Video",
            "AI Video",
            "AI Image",
            "Local Files",
        ]
        assert [
            option["value"] for group in data["groups"] for option in group["options"]
        ] == [
            "pexels",
            "pixabay",
            "coverr",
            "aigei",
            "metaso_minimax",
            "ofox",
            "loomloom",
            "volcengine_seedance",
            "modelflare",
            "hiapi",
            "jalapeno",
            "hotapi",
            "infistar",
            "wavespeed",
            "muapi",
            "comfyui_wan",
            "useapi",
            "yir",
            "pixelrouter", "martllm", "imagineart", "loopling", "beatapi", "studiorouter",
            "openai_image",
            "codex_image",
            "useapi_image",
            "clipcloud_image",
            "fooocus",
            "local",
        ]

        # AppTest 当前不会暴露 Components v2 的内部 DOM，因此同时校验组件声明
        # 确实使用 controlId 关联 label/select，并允许窄屏下标签行自然换行。
        assert "label.htmlFor = data.controlId" in harness.declaration["js"]
        assert "select.id = data.controlId" in harness.declaration["js"]
        assert "flex-wrap: wrap" in harness.declaration["css"]


def test_jalapeno_source_label_follows_the_saved_model():
    for model, label in (
        ("MiniMax-H3", "Jalapeno Cloud · MiniMax H3"),
        ("HappyWan", "Jalapeno Cloud · HappyWan"),
        ("Doubao-Seedance-2-5-260628", "Jalapeno Cloud · Seedance 2.5"),
        ("Doubao-Seedance-2-0-260128", "Jalapeno Cloud"),
    ):
        harness = _GroupedSelectHarness()
        with _running_app(harness, saved_video_source="jalapeno", jalapeno_video_model=model):
            groups = harness.calls[-1]["data"]["groups"]
            option = next(o for group in groups for o in group["options"] if o["value"] == "jalapeno")
            assert option["label"] == label


def test_stock_concurrency_only_appears_for_stock_sources():
    """库存并发仅对库存素材显示，切换来源时保留显式设置。"""
    harness = _GroupedSelectHarness()
    with _running_app(harness) as app:
        stock = next(
            item for item in app.selectbox
            if item.key.startswith("material_concurrency_select_")
        )
        clip = next(
            item for item in app.selectbox
            if item.key.startswith("clip_rendering_concurrency_select_")
        )
        assert stock.value == 1
        assert clip.value == 1

        stock.set_value(4).run()
        clip = next(
            item for item in app.selectbox
            if item.key.startswith("clip_rendering_concurrency_select_")
        )
        clip.set_value(2).run()
        assert config.app["material_concurrency"] == 4
        assert config.app["video_clip_concurrency"] == 2

        for source, show_stock in (
            ("pixabay", True),
            ("coverr", True),
            ("aigei", True),
            ("wavespeed", False),
            ("local", False),
            ("pexels", True),
        ):
            harness.selected = source
            app.run()
            assert [str(item.value) for item in app.exception] == []
            stock_widgets = [
                item for item in app.selectbox
                if item.key.startswith("material_concurrency_select_")
            ]
            assert bool(stock_widgets) is show_stock
            if show_stock:
                assert stock_widgets[0].value == 4
            assert next(
                item for item in app.selectbox
                if item.key.startswith("clip_rendering_concurrency_select_")
            ).value == 2
            assert config.app["material_concurrency"] == 4


def test_material_source_status_refreshes_without_changing_selection_or_order():
    harness = _GroupedSelectHarness()
    with _running_app(
        harness, pexels_api_keys=["fake-pexels-key"], pixabay_api_keys=[],
    ) as app:
        def options():
            return {
                item["value"]: (item["label"], item["status"])
                for group in harness.calls[-1]["data"]["groups"]
                for item in group["options"]
            }

        data = harness.calls[-1]["data"]
        assert data["label"] == "Material Source"
        assert data["settingsLabel"] == "Configure provider"
        assert data["selectionNote"] == ""
        assert options()["pexels"] == ("Pexels", "Configured")
        assert options()["pixabay"] == ("Pixabay", "")
        assert options()["useapi_image"][0] == "useapi.net AI Image"
        assert options()["useapi"][0] == "useapi.net AI Video"
        assert options()["hiapi"][0] == "HiAPI"
        assert options()["hotapi"][0] == "HotAPI"
        assert options()["ofox"][0] == "OfoxAI"
        assert options()["openai_image"][0] == "OpenAI-compatible Image API"
        assert options()["codex_image"][0] == "OpenAI Codex Images"
        original_order = list(options())

        harness.selected = "pixabay"
        app.run()
        assert not app.exception
        assert harness.calls[-1]["data"]["selectionNote"] == "Not configured"
        assert app.session_state["video_source_select_en"] == "pixabay"

        config.app["pixabay_api_keys"] = ["fake-pixabay-key"]
        app.run()
        assert not app.exception
        assert options()["pixabay"] == ("Pixabay", "Configured")
        assert harness.calls[-1]["data"]["selectionNote"] == ""
        assert list(options()) == original_order
        assert app.session_state["video_source_select_en"] == "pixabay"

        harness.selected = "local"
        app.run()
        assert not app.exception
        assert harness.calls[-1]["data"]["selectionNote"] == ""
        assert options()["local"] == ("Local Files", "")
        assert "aria-describedby" in harness.declaration["js"]

        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "image"
        app.run()
        assert not app.exception
        for provider in ("openai_image", "codex_image", "useapi_image"):
            assert app.button(key=f"provider_manager_ai_image_item_{provider}").label == options()[provider][0]


def test_main_llm_selector_updates_active_provider_and_opens_configuration():
    harness = _GroupedSelectHarness()
    with _running_app(harness, llm_provider="openai", hiapi_model_name="custom-hiapi") as app:
        key = "main_llm_provider_select_en_component"
        assert harness.other_calls[key]["data"]["value"] == "openai"
        harness.other_selections[key] = "hiapi"
        app.run()
        assert not app.exception
        assert config.app["llm_provider"] == "hiapi"
        options = {
            item["value"]: item for group in harness.other_calls[key]["data"]["groups"]
            for item in group["options"]
        }
        expected_labels = {
            "moonshot": "Kimi API (Recommended)",
            "kimi_code": "Kimi Code",
            "openai": "OpenAI API",
            "openai_chatgpt": "ChatGPT (OAuth)",
            "openai_codex": "OpenAI Codex",
            "claude_code": "Claude Code",
            "azure": "Azure OpenAI",
            "volcengine": "Volcengine Ark",
        }
        assert {provider: options[provider]["label"] for provider in expected_labels} == expected_labels
        assert {"iflytek", "yapi"}.isdisjoint(options)
        assert options["hiapi"]["description"] == "custom-hiapi"
        assert not any(str(widget.key).startswith("main_llm_model_") for widget in app.text_input)
        assert config.app["hiapi_model_name"] == "custom-hiapi"
        harness.open_llm_settings = True
        app.run()
        assert not app.exception
        assert app.session_state["settings_dialog_open"] is True
        assert app.session_state["settings_llm_browse"] == "hiapi"
        assert {
            provider: app.button(key=f"provider_manager_llm_item_{provider}").label
            for provider in expected_labels
        } == expected_labels
        assert not {
            "provider_manager_llm_item_iflytek",
            "provider_manager_llm_item_yapi",
        }.intersection(button.key for button in app.button)
        app.text_input(key="hiapi_model_name_input").set_value("another-model").run()
        assert not app.exception
        assert config.app["hiapi_model_name"] == "another-model"
        options = {
            item["value"]: item for group in harness.other_calls[key]["data"]["groups"]
            for item in group["options"]
        }
        assert options["hiapi"]["description"] == "another-model"


def test_grouped_tts_selector_preserves_ids_and_applies_first_change():
    harness = _GroupedSelectHarness()
    with _running_app(harness) as app:
        key = "tts_server_select_en_component"
        groups = harness.other_calls[key]["data"]["groups"]
        labels = {item["value"]: item["label"] for group in groups for item in group["options"]}
        assert labels["azure-tts-v1"] == "Microsoft Edge TTS"
        assert labels["azure-tts-v2"] == "Azure Speech"
        assert labels["gemini-tts"] == "Google Gemini TTS"
        assert labels["mimo-tts"] == "Xiaomi MiMo TTS"
        assert labels["minimax-tts"] == "MiniMax Speech"
        values = [item["value"] for group in groups for item in group["options"]]
        assert len(values) == len(set(values)) == 16
        voice_key = "speech_synthesis_select_azure-tts-v1_en"
        payload = harness.voice_calls[f"{voice_key}_component"]["data"]
        harness.voice_event = {
            "action": "select", "value": "en-US-GuyNeural-Male",
            "revision": payload["revision"],
        }
        app.run()
        assert not app.exception
        assert config.ui["voice_name"] == "en-US-GuyNeural-Male"
        harness.other_selections[key] = "gemini-tts"
        app.run()
        assert not app.exception
        assert config.ui["tts_server"] == "gemini-tts"
        assert not any(widget.key == "gemini_tts_api_key_input" for widget in app.text_input)
        harness.open_tts_settings = True
        app.run()
        assert not app.exception
        assert app.session_state["settings_tts_browse"] == "gemini-tts"
        assert app.text_input(key="gemini_tts_api_key_input")
        assert {provider: app.button(key=f"provider_manager_tts_item_{provider}").label
                for provider in labels} == labels
        app.session_state["settings_dialog_open"] = False
        harness.other_selections[key] = "azure-tts-v1"
        app.run()
        assert not app.exception
        assert config.ui["tts_server"] == "azure-tts-v1"
        assert harness.voice_calls[f"{voice_key}_component"]["data"]["value"] == "en-US-GuyNeural-Male"


def test_voice_picker_validates_events_and_supports_native_fallback():
    harness = _GroupedSelectHarness()
    with _running_app(harness) as app:
        key = "speech_synthesis_select_azure-tts-v1_en"
        payload = harness.voice_calls[f"{key}_component"]["data"]
        original = payload["value"]
        harness.voice_event = {
            "action": "select", "value": "unknown-voice", "revision": payload["revision"],
        }
        app.run()
        assert not app.exception
        assert config.ui["voice_name"] == original
        harness.voice_event = {"action": "native", "revision": payload["revision"]}
        app.run()
        assert not app.exception
        assert app.selectbox(key=key).value == original
        app.selectbox(key=key).set_value("en-US-GuyNeural-Male").run()
        assert config.ui["voice_name"] == "en-US-GuyNeural-Male"


def test_subtitle_font_picker_keeps_file_ids_and_disabled_state():
    harness = _GroupedSelectHarness()
    with _running_app(harness) as app:
        key = "font_name_select_en_component"
        data = harness.other_calls[key]["data"]
        assert [group["label"] for group in data["groups"]] == [""]
        options = {item["value"]: item for item in data["groups"][0]["options"]}
        assert options["Charm-Bold.ttf"]["label"] == "Charm · Bold"
        assert options["Charm-Bold.ttf"]["description"] == "Charm-Bold.ttf"

        app.checkbox(key="subtitle_enabled_checkbox").set_value(True).run()
        harness.other_selections[key] = "Charm-Bold.ttf"
        app.run()
        assert not app.exception
        assert config.ui["font_name"] == "Charm-Bold.ttf"
        assert harness.other_calls[key]["data"]["value"] == "Charm-Bold.ttf"

        app.checkbox(key="subtitle_enabled_checkbox").set_value(False).run()
        assert harness.other_calls[key]["data"]["disabled"] is True
        harness.other_selections[key] = "Charm-Regular.ttf"
        app.run()
        assert config.ui["font_name"] == "Charm-Bold.ttf"
        harness.other_selections.pop(key)
        app.button(key="restore_default_subtitle_settings").click().run()
        assert not app.exception
        assert config.ui["font_name"] != "Charm-Bold.ttf"
        assert harness.other_calls[key]["data"]["value"] == config.ui["font_name"]
