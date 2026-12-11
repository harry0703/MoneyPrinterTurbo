import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from app.config import config
from app.providers.tts import azure, elevenlabs, gemini, mimo, minimax, self_hosted, siliconflow, voxcpm


ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"
I18N_DIR = ROOT_DIR / "webui" / "i18n"
LOCALES = ("de", "en", "es", "id", "pt", "ru", "tr", "vi", "zh")

# 每个服务商只维护一个官方入口。Chatterbox 是自托管服务，没有统一的 Key
# 领取平台，因此链接到实际使用的兼容服务配置说明，避免误导用户注册第三方账号。
TTS_API_KEY_LABELS = {
    "Speech Key": "portal.azure.com",
    "SiliconFlow API Key": "cloud.siliconflow.cn/account/ak",
    "Gemini API Key": "aistudio.google.com/app/apikey",
    "MiMo API Key": "mimo.mi.com/docs/",
    "MiniMax TTS API Key": "platform.minimaxi.com",
    "ElevenLabs API Key": "elevenlabs.io/app/settings/api-keys",
    "Chatterbox API Key": "github.com/travisvn/chatterbox-tts-api",
    "VoxCPM API Key": "platform.modelbest.cn/console/keys",
}

TTS_PROVIDER_WIDGETS = {
    "azure-tts-v2": ("azure_speech_key_input", "Speech Key"),
    "siliconflow": ("siliconflow_api_key_input", "SiliconFlow API Key"),
    "gemini-tts": ("gemini_tts_api_key_input", "Gemini API Key"),
    "mimo-tts": ("mimo_tts_api_key_input", "MiMo API Key"),
    "minimax-tts": ("minimax_tts_api_key_input", "MiniMax TTS API Key"),
    "elevenlabs": ("elevenlabs_api_key_input", "ElevenLabs API Key"),
    "chatterbox": ("chatterbox_api_key_input", "Chatterbox API Key"),
    "voxcpm": ("voxcpm_api_key_input", "VoxCPM API Key"),
}


def _load_translation(locale: str) -> dict:
    """直接读取语言文件，确保断言覆盖用户实际看到的最终 Markdown 标签。"""
    data = json.loads((I18N_DIR / f"{locale}.json").read_text(encoding="utf-8"))
    return data["Translation"]


def _widget_by_key(elements, key: str):
    """Streamlit 控件标签会翻译，使用稳定业务 key 定位真实输入框。"""
    return next(
        item
        for item in elements
        if str(getattr(item, "key", "")) == key
        or str(getattr(item, "key", "")).startswith(f"{key}_")
    )


def test_all_tts_api_key_labels_include_an_official_configuration_link():
    """所有语言都应保留服务商名称和可点击入口，避免翻译时丢失链接。"""
    for locale in LOCALES:
        translations = _load_translation(locale)
        for label_key, expected_host in TTS_API_KEY_LABELS.items():
            label = translations[label_key]
            assert expected_host in label, f"{locale}: {label_key}"
            assert "](" in label, f"{locale}: {label_key}"


def test_tts_provider_inputs_render_the_standardized_labels():
    """实际切换每个 TTS Provider，确认输入框没有绕过统一后的翻译标签。"""
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="azure-tts-v1",
        voice_name="",
    )
    translations = _load_translation("zh")

    with (
        patch.object(config, "ui", test_ui),
        patch.object(config, "save_config"),
        patch.object(azure, "get_all_azure_voices", return_value=[]),
        patch.object(siliconflow, "get_siliconflow_voices", return_value=[]),
        patch.object(gemini, "get_gemini_voices", return_value=[]),
        patch.object(mimo, "get_mimo_voices", return_value=[]),
        patch.object(elevenlabs, "get_elevenlabs_voices", return_value=[]),
        patch.object(self_hosted, "get_chatterbox_voices", return_value=[]),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "zh"
        app.run()

        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "tts"
        app.run()
        for provider, (widget_key, label_key) in TTS_PROVIDER_WIDGETS.items():
            _widget_by_key(app.button, f"provider_manager_tts_item_{provider}").click().run()
            assert not app.exception
            # Browsing a configuration never changes the active creation provider.
            assert test_ui["tts_server"] == "azure-tts-v1"

            api_key_input = _widget_by_key(app.text_input, widget_key)
            assert api_key_input.label == translations[label_key]
            assert api_key_input.proto.type == api_key_input.proto.PASSWORD
            assert not getattr(api_key_input.proto, "help", "")

    assert [str(item.value) for item in app.exception] == []


def test_voxcpm_settings_render_model_and_endpoint_fields():
    test_config = dict(
        config.voxcpm,
        api_key="",
        model_id="speech-model",
        base_url=voxcpm.VOXCPM_DEFAULT_BASE_URL,
        voice_id=voxcpm.VOXCPM_DEFAULT_VOICE,
    )
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="voxcpm",
        voice_name="voxcpm:default",
    )

    with (
        patch.object(config, "voxcpm", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "tts"
        app.run()

    api_key_input = _widget_by_key(app.text_input, "voxcpm_api_key_input")
    assert api_key_input.proto.type == api_key_input.proto.PASSWORD
    assert _widget_by_key(app.text_input, "voxcpm_model_id_input").value == "speech-model"
    assert (
        _widget_by_key(app.text_input, "voxcpm_base_url_input").value
        == voxcpm.VOXCPM_DEFAULT_BASE_URL
    )
    speed_input = _widget_by_key(app.selectbox, "voice_rate_select")
    assert speed_input.disabled
    assert "does not support numeric speed" in speed_input.help
    assert [str(item.value) for item in app.exception] == []


@pytest.mark.parametrize(
    ("tts_server", "voice_name", "disabled", "speed_help"),
    [
        (
            "gemini-tts",
            "gemini:Zephyr-Bright",
            True,
            "Gemini TTS does not support numeric speed adjustment.",
        ),
        (
            "mimo-tts",
            "mimo:mimo_default-Female",
            True,
            "MiMo TTS does not support numeric speed adjustment.",
        ),
        (
            "azure-tts-v1",
            "en-US-AriaNeural-Female",
            False,
            "Applies only to automatic voiceover. 1.0× is the normal speed.",
        ),
    ],
)
def test_speed_selector_is_disabled_for_providers_without_a_speed_setting(
    tts_server, voice_name, disabled, speed_help
):
    """Gemini and MiMo, like VoxCPM, have no speed setting; the saved speed is kept."""
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server=tts_server,
        voice_name=voice_name,
        voice_rate=1.5,
    )

    with (
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.run()

    speed_input = _widget_by_key(app.selectbox, "voice_rate_select")
    assert speed_input.disabled == disabled
    assert speed_input.help == speed_help
    assert speed_input.value == 1.5
    assert test_ui["voice_rate"] == 1.5
    assert [str(item.value) for item in app.exception] == []


def test_voxcpm_settings_render_reference_audio_with_cloud_notice():
    test_config = dict(
        config.voxcpm,
        api_key="",
        model_id="speech-model",
        base_url=voxcpm.VOXCPM_DEFAULT_BASE_URL,
        voice_id=voxcpm.VOXCPM_DEFAULT_VOICE,
    )
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="voxcpm",
        voice_name="voxcpm:default",
    )

    with (
        patch.object(config, "voxcpm", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.run()

    uploader = _widget_by_key(app.file_uploader, "voxcpm_reference_audio_uploader")
    assert uploader.label == "VoxCPM Reference Audio (Optional)"
    assert "short reference clip" in uploader.help
    assert any("sent to ModelBest" in str(item.value) for item in app.caption)
    assert "voxcpm_reference_audio" not in test_config
    assert [str(item.value) for item in app.exception] == []


def test_voxcpm_reconnect_restores_saved_key_instead_of_clearing_it():
    """Streamlit 重连重放空密码状态时，VoxCPM Key 仍应保留。"""
    test_config = dict(config.voxcpm, api_key="saved-voxcpm-key")
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="voxcpm",
        voice_name="voxcpm:default",
    )

    with (
        patch.object(config, "voxcpm", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "tts"
        app.session_state["voxcpm_api_key_input"] = ""
        app.run()

    assert test_config["api_key"] == "saved-voxcpm-key"
    assert app.session_state["voxcpm_api_key_input"] == "saved-voxcpm-key"
    assert [str(item.value) for item in app.exception] == []


def test_elevenlabs_reconnect_restores_saved_key_before_loading_voices():
    """
    服务重启后浏览器可能重放空密码状态；WebUI 应保留配置并在当前 rerun 就用
    已保存的 Key 加载音色，而不是只避免写空、却继续以空 Key 请求服务。
    """
    test_config = dict(config.elevenlabs, api_key="saved-key")
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="elevenlabs",
        voice_name="",
    )

    with (
        patch.object(config, "elevenlabs", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(elevenlabs, "get_elevenlabs_voices", return_value=[]) as get_voices,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "tts"
        app.session_state["elevenlabs_api_key_input"] = ""
        app.run()

    assert test_config["api_key"] == "saved-key"
    assert app.session_state["elevenlabs_api_key_input"] == "saved-key"
    assert get_voices.call_count >= 1
    assert all(call.args == ("saved-key",) for call in get_voices.call_args_list)
    assert [str(item.value) for item in app.exception] == []


def test_elevenlabs_environment_key_is_used_without_persisting_it():
    """环境变量可以驱动音色加载，但不能被 WebUI 自动复制进 config.toml。"""
    test_config = dict(config.elevenlabs, api_key="")
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="elevenlabs",
        voice_name="",
    )

    with (
        patch.object(config, "elevenlabs", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
        patch.dict(os.environ, {"ELEVENLABS_API_KEY": "env-key"}),
        patch.object(elevenlabs, "get_elevenlabs_voices", return_value=[]) as get_voices,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "tts"
        app.run()

    assert test_config["api_key"] == ""
    assert app.session_state["elevenlabs_api_key_input"] == "env-key"
    assert get_voices.call_count >= 1
    assert all(call.args == ("env-key",) for call in get_voices.call_args_list)
    assert [str(item.value) for item in app.exception] == []


def test_minimax_reconnect_restores_saved_tts_key():
    """浏览器重连后的空状态不能清除已经保存的 MiniMax TTS Key。"""
    test_config = dict(config.minimax_tts, api_key="saved-tts-key", base_url=minimax.MINIMAX_TTS_GLOBAL_URL)
    test_ui = dict(config.ui, voice_mode="tts", tts_server="minimax-tts", voice_name="")

    with (
        patch.object(config, "minimax_tts", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "tts"
        app.session_state["minimax_tts_api_key_input"] = ""
        app.run()

    assert test_config["api_key"] == "saved-tts-key"
    assert app.session_state["minimax_tts_api_key_input"] == "saved-tts-key"
    assert [str(item.value) for item in app.exception] == []


def test_minimax_shared_llm_key_is_not_duplicated_in_tts_config():
    """共享 LLM Key 应自动匹配区域，但不能被复制进 TTS 专用配置。"""
    test_config = dict(config.minimax_tts, api_key="", base_url="")
    test_app_config = dict(
        config.app,
        minimax_api_key="shared-cn-key",
        minimax_base_url="https://api.minimaxi.com/v1",
    )
    test_ui = dict(config.ui, voice_mode="tts", tts_server="minimax-tts", voice_name="")

    with (
        patch.object(config, "minimax_tts", test_config),
        patch.object(config, "app", test_app_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "tts"
        app.run()

        api_key_input = _widget_by_key(app.text_input, "minimax_tts_api_key_input")
        endpoint_select = _widget_by_key(app.selectbox, "minimax_tts_endpoint_select")
        assert api_key_input.value == "shared-cn-key"
        assert test_config["api_key"] == ""
        assert endpoint_select.value == minimax.MINIMAX_TTS_CN_URL
        assert endpoint_select.disabled
        # Editing the shared credential must not turn the previous value
        # displayed by the TTS widget into a dedicated credential.
        test_app_config["minimax_api_key"] = "updated-shared-key"
        app.run()
        assert not app.exception
        api_key_input = _widget_by_key(app.text_input, "minimax_tts_api_key_input")
    assert api_key_input.value == "updated-shared-key"
    assert test_config["api_key"] == ""
    assert endpoint_select.value == minimax.MINIMAX_TTS_CN_URL
    assert endpoint_select.disabled
    assert [str(item.value) for item in app.exception] == []


def test_minimax_voice_selector_accepts_a_custom_voice_id():
    """MiniMax 通用音色选择器应开启列表外 Voice ID 输入能力。"""
    test_config = dict(
        config.minimax_tts,
        api_key="test-key",
        base_url=minimax.MINIMAX_TTS_GLOBAL_URL,
        voice_id="old-voice",
    )
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="minimax-tts",
        voice_name="minimax:old-voice",
    )

    with (
        patch.object(config, "minimax_tts", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.session_state["voice_picker_native"] = True
        app.run()
        voice_select = _widget_by_key(
            app.selectbox,
            "speech_synthesis_select_minimax-tts",
        )

    assert voice_select.proto.accept_new_options
    assert voice_select.value == "minimax:old-voice"
    assert [str(item.value) for item in app.exception] == []


def test_minimax_voices_load_only_on_demand_and_sync_the_selected_voice():
    """音色列表只在用户点击后加载，选择结果应同步到配置和通用音色控件。"""
    test_config = dict(
        config.minimax_tts,
        api_key="test-key",
        base_url=minimax.MINIMAX_TTS_CN_URL,
        voice_id="old-voice",
    )
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="minimax-tts",
        voice_name="minimax:old-voice",
    )
    catalog = [
        {
            "voice_id": "Chinese (Mandarin)_News_Anchor",
            "voice_name": "新闻女声",
            "voice_type": "system",
        },
        {
            "voice_id": "English_expressive_narrator",
            "voice_name": "Expressive Narrator",
            "voice_type": "system",
        },
    ]

    with (
        patch.object(config, "minimax_tts", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(
            minimax,
            "get_minimax_voice_catalog",
            return_value=catalog,
        ) as get_catalog,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "zh"
        app.session_state["voice_picker_native"] = True
        app.run()

        # 普通页面 rerun 不能主动消耗 MiniMax API；只有点击按钮才查询。
        get_catalog.assert_not_called()
        _widget_by_key(app.button, "load_minimax_voices_button").click().run()
        get_catalog.assert_called_once_with(
            api_key="test-key",
            endpoint=minimax.MINIMAX_TTS_CN_URL,
            voice_type="all",
        )

        voice_select = _widget_by_key(
            app.selectbox,
            "speech_synthesis_select_minimax-tts",
        )
        voice_select.set_value("minimax:Chinese (Mandarin)_News_Anchor").run()

        assert test_config["voice_id"] == "Chinese (Mandarin)_News_Anchor"
        assert voice_select.value == "minimax:Chinese (Mandarin)_News_Anchor"

    voice_select = _widget_by_key(app.selectbox, "speech_synthesis_select_minimax-tts")
    assert voice_select.proto.accept_new_options
    assert test_config["voice_id"] == "Chinese (Mandarin)_News_Anchor"
    assert test_ui["voice_name"] == "minimax:Chinese (Mandarin)_News_Anchor"
    assert voice_select.value == "minimax:Chinese (Mandarin)_News_Anchor"
    assert get_catalog.call_count == 1
    assert not any(item.label == "MiniMax TTS Voice ID" for item in app.text_input)
    assert not any(item.label == "MiniMax Voice Catalog" for item in app.selectbox)
    assert [str(item.value) for item in app.exception] == []



def test_elevenlabs_catalog_failure_preserves_voice_and_can_retry():
    saved_voice = "elevenlabs:existing:Existing"
    test_config = dict(config.elevenlabs, api_key="saved-key")
    test_ui = dict(config.ui, voice_mode="tts", tts_server="elevenlabs", voice_name=saved_voice)
    with (
        patch.object(config, "elevenlabs", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(elevenlabs, "get_elevenlabs_voices", side_effect=[None, ["elevenlabs:new:New"]]) as get_voices,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.run()
        assert not app.exception
        assert test_ui["voice_name"] == saved_voice
        app.run()
        assert get_voices.call_count == 1
        app.button(key="refresh_elevenlabs_voice_catalog").click().run()
        assert not app.exception
        assert get_voices.call_count == 2
        assert test_ui["voice_name"] == saved_voice


def test_active_minimax_repairs_legacy_model_without_opening_settings():
    test_config = dict(config.minimax_tts, api_key="test-key", model_id="obsolete-model")
    test_ui = dict(config.ui, voice_mode="tts", tts_server="minimax-tts", voice_name="")
    with (
        patch.object(config, "minimax_tts", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.run()
        assert not app.exception
        assert test_config["model_id"] == minimax.MINIMAX_TTS_DEFAULT_MODEL
        assert not any(str(item.key).startswith("minimax_tts_model_select") for item in app.selectbox)


def test_minimax_endpoint_can_resolve_pending_settings_without_mutating_runtime():
    assert minimax.get_minimax_tts_endpoint(
        tts_settings={"api_key": "dedicated", "base_url": minimax.MINIMAX_TTS_CN_URL},
        app_settings={"minimax_base_url": "https://api.minimax.io/v1"},
    ) == minimax.MINIMAX_TTS_CN_URL
    assert minimax.get_minimax_tts_endpoint(
        tts_settings={"api_key": "", "base_url": minimax.MINIMAX_TTS_GLOBAL_URL},
        app_settings={"minimax_base_url": "https://api.minimaxi.com/v1"},
    ) == minimax.MINIMAX_TTS_CN_URL


def test_minimax_native_fallback_preserves_opaque_custom_voice():
    identity = "Brand-Female-Narrator:custom"
    saved = f"minimax:{identity}"
    test_config = dict(config.minimax_tts, api_key="test-key", voice_id=identity)
    test_ui = dict(config.ui, voice_mode="tts", tts_server="minimax-tts", voice_name=saved)
    catalog = [
        {"voice_id": "system-id", "voice_name": "System", "voice_type": "system"},
        {"voice_id": "cloned-id", "voice_name": "Cloned", "voice_type": "voice_cloning"},
    ]
    with (
        patch.object(config, "minimax_tts", test_config),
        patch.object(config, "ui", test_ui),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(minimax, "get_minimax_voice_catalog", return_value=catalog) as load,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.session_state["voice_picker_native"] = True
        app.run()
        load.assert_not_called()
        _widget_by_key(app.button, "load_minimax_voices_button").click().run()
        assert not app.exception
        voice_select = _widget_by_key(app.selectbox, "speech_synthesis_select_minimax-tts")
        assert voice_select.value == saved
        assert voice_select.proto.accept_new_options
        assert test_config["voice_id"] == identity
        assert test_ui["voice_name"] == saved
        assert load.call_count == 1
