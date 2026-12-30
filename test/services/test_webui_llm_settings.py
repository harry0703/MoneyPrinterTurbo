from pathlib import Path
from unittest.mock import patch

import requests
import pytest
from streamlit.testing.v1 import AppTest

from app.config import config
from app.providers.llm.adapters import openai as openai_adapter
from app.services import kimi_code_oauth
from app.services import llm
from webui.accounts import kimi_login


ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"


def _widget_by_key(elements, key):
    return next(
        item
        for item in elements
        if str(getattr(item, "key", "")) == key
        or str(getattr(item, "key", "")).startswith(f"{key}_")
    )


def _click_kimi_login_link(app, key="kimi_code_login_button"):
    # AppTest 尚未提供 LinkButton.click；向真实 widget 发送与浏览器相同的
    # trigger_value，不把生产 link_button 替换成普通按钮。
    link = next(item for item in app.get("link_button") if item.proto.id.endswith(key))
    states = app._tree.get_widget_states()
    states.widgets.add(id=link.proto.id, trigger_value=True)
    return app._run(states)


def _make_kimi_poll_due(app):
    flow = dict(app.session_state[kimi_login.FLOW_KEY])
    flow["next_poll_at"] = 0
    app.session_state[kimi_login.FLOW_KEY] = flow
    return app.run()


@pytest.mark.parametrize("provider,base_url,model,tip", [
    ("fluxionai", "https://fluxionai.space/v1", "gpt-5.5", "OpenAI 接口分组"),
    ("apixo", "https://llm.apixo.ai/v1", "gpt-5.4-mini", "OpenAI Responses API"),
    ("modelflare", "https://modelflare.dev/v1", "gpt-5.6-sol", "Modelflare 入口"),
    ("hiapi", "https://api.hiapi.sh/v1", "deepseek-v4-flash", "接入指南"),
    ("hotapi", "https://api.hotapi.ai/v1", "qwen3.8-27b-spicy", "接入指南"),
    ("88api", "https://api.88api.net/v1", "deepseek-v4-flash", "88API 官网"),
    ("a6api", "https://a6api666.top/v1", "deepseek-v4-flash", "令牌与模型路由"),
    ("modelgo", "https://api.modelgo.ai/v1", "deepseek-flash", "ModelGo 入口"),
])
def test_gateway_settings_defaults_and_connection_button(provider, base_url, model, tip):
    """真实运行 Streamlit 组件：检查默认值、配置覆盖及连接测试入口，不写用户配置。"""
    app_config = dict(
        config.app,
        llm_provider=provider,
        **{f"{provider}_{suffix}": "" for suffix in ("api_key", "base_url", "model_name")},
    )
    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="zh")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(
            llm, "test_connection", return_value=(True, "", 0.1)
        ) as test_connection,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "zh"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        assert not app.exception
        assert app.session_state["settings_llm_browse"] == provider
        assert app.button(key=f"provider_manager_llm_item_{provider}")
        assert (
            _widget_by_key(app.text_input, f"{provider}_base_url_custom_input").value
            == base_url
        )
        assert (
            _widget_by_key(app.text_input, f"{provider}_model_name_input").value
            == model
        )
        assert app_config[f"{provider}_base_url"] == ""
        assert app_config[f"{provider}_model_name"] == ""
        assert any(tip in str(item.value) for item in app.markdown)
        assert not any(
            str(item.value).startswith("##### ") for item in app.markdown
        )
        assert not any(item.label == "配置说明" for item in app.expander)
        assert any(
            "使用中" in str(item.value) and "未配置" in str(item.value)
            for item in app.caption
        )
        _widget_by_key(app.text_input, f"{provider}_api_key_input").set_value(
            "test-ui-key"
        ).run()
        _widget_by_key(app.text_input, f"{provider}_model_name_input").set_value(
            "custom-model"
        ).run()
        _widget_by_key(app.text_input, f"{provider}_base_url_custom_input").set_value(
            "https://gateway.example.com/v1"
        ).run()
        assert app_config[f"{provider}_api_key"] == "test-ui-key"
        assert app_config[f"{provider}_model_name"] == "custom-model"
        assert app_config[f"{provider}_base_url"] == "https://gateway.example.com/v1"
        _widget_by_key(app.button, "test_llm_connection_button").click().run()
        test_connection.assert_called_once()
        tested = test_connection.call_args.kwargs["app_config"]
        assert tested["llm_provider"] == provider
        assert tested[f"{provider}_model_name"] == "custom-model"
        assert not app.exception


def test_infistar_settings_defaults_and_custom_configuration():
    """真实运行设置页，确认默认模型、赞助商说明及可保存的自定义配置。"""
    app_config = dict(
        config.app,
        llm_provider="infistar",
        infistar_api_key="",
        infistar_base_url="",
        infistar_model_name="",
    )
    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="zh")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(llm, "test_connection", return_value=(True, "", 0.1)) as connection,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "zh"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        assert not app.exception
        assert app.session_state["settings_llm_browse"] == "infistar"
        assert app.button(key="provider_manager_llm_item_infistar")
        assert (
            _widget_by_key(app.text_input, "infistar_base_url_custom_input").value
            == "https://infistar.cc/v1"
        )
        assert (
            _widget_by_key(app.text_input, "infistar_model_name_input").value
            == "gpt-6-luna"
        )
        assert app_config["infistar_base_url"] == ""
        assert app_config["infistar_model_name"] == ""
        assert any("项目赞助商" in str(item.value) for item in app.markdown)

        _widget_by_key(app.text_input, "infistar_api_key_input").set_value(
            "test-ui-key"
        ).run()
        _widget_by_key(app.text_input, "infistar_model_name_input").set_value(
            "custom-model"
        ).run()
        _widget_by_key(app.text_input, "infistar_base_url_custom_input").set_value(
            "https://gateway.example.com/v1"
        ).run()
        assert app_config["infistar_api_key"] == "test-ui-key"
        assert app_config["infistar_model_name"] == "custom-model"
        assert app_config["infistar_base_url"] == "https://gateway.example.com/v1"
        _widget_by_key(app.button, "test_llm_connection_button").click().run()
        connection.assert_called_once()
        assert not app.exception


def test_kimi_platform_selection_keeps_endpoint_configuration_consistent():
    """Kimi 平台切换必须同步 Base URL，并只允许自定义模式编辑地址。"""
    app_config = dict(
        config.app,
        llm_provider="moonshot",
        moonshot_api_key="",
        moonshot_base_url="",
        moonshot_model_name="",
    )
    ui_config = dict(config.ui, language="en")

    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", ui_config),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(
            llm,
            "test_connection",
            return_value=(False, "401 Invalid Authentication", 0.1),
        ),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()

        assert [str(item.value) for item in app.exception] == []
        endpoint_select = _widget_by_key(
            app.selectbox,
            "moonshot_service_endpoint_select",
        )
        global_base_url = _widget_by_key(
            app.text_input,
            "moonshot_base_url_global_input",
        )
        assert endpoint_select.value == "global"
        assert global_base_url.value == "https://api.moonshot.ai/v1"
        assert global_base_url.disabled is True
        assert app_config["moonshot_base_url"] == "https://api.moonshot.ai/v1"
        global_tips = "\n".join(str(item.value) for item in app.markdown)
        assert (
            "https://platform.kimi.ai?track_id=track-9e3b711aa2594e378f6fe5b8de718a76&aff=moneyprinterturbo"
            in global_tips
        )
        assert (
            "https://platform.kimi.ai/docs/models?track_id=track-9e3b711aa2594e378f6fe5b8de718a76&aff=moneyprinterturbo"
            in global_tips
        )
        assert "offer ends December 31, 2026" in global_tips

        endpoint_select.set_value("china").run()
        china_base_url = _widget_by_key(
            app.text_input,
            "moonshot_base_url_china_input",
        )
        assert china_base_url.value == "https://api.moonshot.cn/v1"
        assert china_base_url.disabled is True
        # 中国站是 Registry 的兼容默认值，不应重复写入用户配置。
        assert app_config["moonshot_base_url"] == ""
        china_tips = "\n".join(str(item.value) for item in app.markdown)
        assert (
            "https://platform.kimi.com?track_id=track-6eec1e56a4494e52adcaebbcbbefce59&aff=moneyprinterturbo"
            in china_tips
        )
        assert (
            "https://platform.kimi.com/docs/models?track_id=track-6eec1e56a4494e52adcaebbcbbefce59&aff=moneyprinterturbo"
            in china_tips
        )

        endpoint_select = _widget_by_key(
            app.selectbox,
            "moonshot_service_endpoint_select",
        )
        endpoint_select.set_value("custom").run()
        custom_base_url = _widget_by_key(
            app.text_input,
            "moonshot_base_url_custom_input",
        )
        assert custom_base_url.value == ""
        assert custom_base_url.disabled is False
        custom_base_url.set_value("https://gateway.example.com/v1").run()
        assert app_config["moonshot_base_url"] == "https://gateway.example.com/v1"

        endpoint_select = _widget_by_key(
            app.selectbox,
            "moonshot_service_endpoint_select",
        )
        endpoint_select.set_value("global").run()
        _widget_by_key(app.button, "test_llm_connection_button").click().run()
        error_messages = [str(item.value) for item in app.error]
        assert any("platform.kimi.ai" in message for message in error_messages)
        assert any("api.moonshot.ai" in message for message in error_messages)
        assert any(
            "401 Invalid Authentication" in message for message in error_messages
        )


def test_configure_llm_target_opens_settings_on_llm_tab():
    """A stable LLM navigation target is consumed once, including localized tabs."""
    with patch.object(config, "try_save_config", return_value=True):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        assert not app.exception
        assert app.session_state["settings_dialog_tabs_en"] == "LLM Settings"
        assert "settings_dialog_target_tab" not in app.session_state


def test_material_settings_target_uses_localized_tab_state_and_is_consumed():
    """素材快捷入口保存稳定业务 ID，渲染时再解析当前语言标签。"""
    with patch.object(config, "try_save_config", return_value=True):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "zh"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "material"
        app.run()

        assert [str(item.value) for item in app.exception] == []
        assert app.session_state["settings_dialog_tabs_zh"] == "素材来源设置"
        assert "settings_dialog_target_tab" not in app.session_state


def test_ai_video_settings_prioritize_sponsors_and_own_shengsuan_key():
    """视频 Provider 应按约定的赞助商顺序展示，胜算云密钥只在设置中管理。"""
    app_config = dict(
        config.app,
        llm_provider="openai",
        script_generation_backend="loomloom",
        video_source="pexels",
        loomloom_api_token="initial-token",
    )
    ui_config = dict(config.ui, language="en")

    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", ui_config),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "video"
        app.session_state["settings_material_providers"] = {"ai_video": "loomloom"}
        app.run()

        keys = [
            item.key.removeprefix("provider_manager_ai_video_item_")
            for item in app.button
            if str(item.key).startswith("provider_manager_ai_video_item_")
        ]
        assert keys == [
            "metaso_minimax", "ofox", "loomloom", "volcengine_seedance",
            "modelflare", "hiapi", "jalapeno", "hotapi", "infistar", "wavespeed",
            "muapi", "comfyui_wan", "useapi", "yir", "pixelrouter", "martllm", "imagineart", "loopling", "beatapi", "studiorouter",
        ]
        assert app.session_state["settings_material_providers"]["ai_video"] == "loomloom"
        assert any(
            "https://console.shengsuanyun.com/user/keys" in str(item.value)
            for item in app.markdown
        )

        settings_token = _widget_by_key(
            app.text_input,
            "loomloom_api_token_input",
        )
        assert settings_token.value == "initial-token"
        assert all(item.key != "loomloom_user_api_token" for item in app.text_input)

        settings_token.set_value("settings-token").run()
        assert app_config["loomloom_api_token"] == "settings-token"
        assert (
            _widget_by_key(
                app.text_input,
                "loomloom_api_token_input",
            ).value
            == "settings-token"
        )
        assert [str(item.value) for item in app.exception] == []


def test_kimi_code_device_authorization_network_error_is_recoverable():
    """设备授权请求超时：页面不抛异常，提示网络错误，登录按钮保留可直接重试。"""
    # 本地 config 可能存有真实 Kimi 凭证，必须剔除，否则面板直接显示已授权态。
    app_config = {
        key: value
        for key, value in dict(config.app, llm_provider="kimi_code").items()
        if not key.startswith("kimi_code_")
    }
    app_config["llm_provider"] = "kimi_code"

    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="en")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(
            kimi_code_oauth,
            "request_device_code",
            side_effect=requests.exceptions.ConnectTimeout("boom"),
        ),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        assert not app.exception

        _widget_by_key(app.button, "kimi_code_login_button").click().run()

        assert not app.exception
        error_messages = [str(item.value) for item in app.error]
        assert any("network error" in message.lower() for message in error_messages)
        # 流程未建立，登录按钮仍在，用户可直接重试。
        assert "kimi_code_oauth_flow" not in app.session_state
        _widget_by_key(app.button, "kimi_code_login_button")


def test_kimi_code_poll_network_error_retries_then_offers_restart():
    """轮询阶段的网络错误不清除流程：自动重试，连续失败后回到可重新登录状态。"""
    app_config = {
        key: value
        for key, value in dict(config.app, llm_provider="kimi_code").items()
        if not key.startswith("kimi_code_")
    }
    app_config["llm_provider"] = "kimi_code"
    device_payload = {
        "device_code": "dc-1",
        "user_code": "ABCD-EFGH",
        "verification_uri_complete": "https://www.kimi.com/code/authorize_device?user_code=ABCD-EFGH",
        "interval": 2,
    }

    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="en")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(
            kimi_code_oauth, "request_device_code", return_value=device_payload
        ),
        patch.object(
            kimi_code_oauth,
            "poll_token",
            side_effect=requests.exceptions.ReadTimeout("boom"),
        ) as poll_mock,
        patch.object(kimi_code_oauth, "store_token_bundle") as store_mock,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        assert not app.exception

        _widget_by_key(app.selectbox, "kimi_code_service_endpoint_select").set_value(
            "china"
        ).run()
        _click_kimi_login_link(app)
        assert poll_mock.call_count == 0
        for _ in range(5):
            _make_kimi_poll_due(app)

        # 每个计时 tick 只请求一次，连续失败后结束流程并显示新的登录链接。
        assert not app.exception
        assert poll_mock.call_count == 5
        store_mock.assert_not_called()
        assert "kimi_code_oauth_flow" not in app.session_state
        error_messages = [str(item.value) for item in app.error]
        assert any("network error" in message.lower() for message in error_messages)
        assert any(
            item.proto.id.endswith("kimi_code_login_button")
            for item in app.get("link_button")
        )


def test_kimi_code_pending_then_success_completes_flow():
    """轮询 pending 后继续等待，授权成功后写入凭证并结束流程。"""
    app_config = {
        key: value
        for key, value in dict(config.app, llm_provider="kimi_code").items()
        if not key.startswith("kimi_code_")
    }
    app_config["llm_provider"] = "kimi_code"
    device_payload = {
        "device_code": "dc-1",
        "user_code": "ABCD-EFGH",
        "verification_uri_complete": "https://www.kimi.com/code/authorize_device?user_code=ABCD-EFGH",
        "interval": 2,
    }
    token_payload = {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 900}

    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="en")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(
            kimi_code_oauth, "request_device_code", return_value=device_payload
        ),
        patch.object(
            kimi_code_oauth,
            "poll_token",
            side_effect=[{"pending": True}, token_payload],
        ),
        patch.object(kimi_code_oauth, "store_token_bundle") as store_mock,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        assert not app.exception

        _widget_by_key(app.selectbox, "kimi_code_service_endpoint_select").set_value(
            "china"
        ).run()
        _click_kimi_login_link(app)
        _make_kimi_poll_due(app)
        assert kimi_login.FLOW_KEY in app.session_state
        store_mock.assert_not_called()
        _make_kimi_poll_due(app)

        assert not app.exception
        store_mock.assert_called_once_with(
            "china",
            token_payload,
            expected_generation=kimi_code_oauth.authorization_generation(),
        )
        assert "kimi_code_oauth_flow" not in app.session_state


def test_kimi_login_opens_selected_region_and_waits_until_clicked():
    """按钮已携带正确站点链接；选择 Provider 不开始轮询或重复申请授权码。"""
    app_config = {
        key: value
        for key, value in config.app.items()
        if not key.startswith("kimi_code_")
    }
    app_config["llm_provider"] = "kimi_code"

    def issue_code(region):
        return {
            "device_code": f"device-{region}",
            "user_code": "TEST-CODE",
            "verification_uri_complete": f"https://www.kimi.{'com' if region == 'china' else 'ai'}/code/authorize_device?user_code=TEST-CODE",
            "interval": 5,
            "expires_in": 600,
        }

    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="en")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(
            kimi_code_oauth, "request_device_code", side_effect=issue_code
        ) as issue,
        patch.object(
            kimi_code_oauth, "poll_token", return_value={"pending": True}
        ) as poll,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        app.run()
        assert issue.call_count == 1
        poll.assert_not_called()
        assert kimi_login.FLOW_KEY not in app.session_state
        link = next(
            item
            for item in app.get("link_button")
            if item.proto.id.endswith("kimi_code_login_button")
        )
        assert link.proto.type == "primary"
        assert link.proto.ignore_rerun is False
        assert link.proto.url.startswith("https://www.kimi.ai/")

        _widget_by_key(app.selectbox, "kimi_code_service_endpoint_select").set_value(
            "china"
        ).run()
        assert issue.call_count == 2
        link = next(
            item
            for item in app.get("link_button")
            if item.proto.id.endswith("kimi_code_login_button")
        )
        assert link.proto.url.startswith("https://www.kimi.com/")
        _click_kimi_login_link(app)
        poll.assert_not_called()
        assert app.session_state[kimi_login.FLOW_KEY]["region"] == "china"


def test_kimi_poll_slow_down_and_cancel_do_not_busy_loop():
    """遵守服务端轮询间隔；取消后不会再用旧授权码请求 token。"""
    app_config = {
        key: value
        for key, value in config.app.items()
        if not key.startswith("kimi_code_")
    }
    app_config["llm_provider"] = "kimi_code"
    payload = {
        "device_code": "review-device",
        "user_code": "TEST-CODE",
        "verification_uri_complete": "https://www.kimi.com/code/authorize_device?user_code=TEST-CODE",
        "interval": 5,
        "expires_in": 600,
    }
    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="en")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(kimi_code_oauth, "request_device_code", return_value=payload),
        patch.object(
            kimi_code_oauth,
            "poll_token",
            return_value={"pending": True, "slow_down": True},
        ) as poll,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        _click_kimi_login_link(app)
        _make_kimi_poll_due(app)
        assert poll.call_count == 1
        assert app.session_state[kimi_login.FLOW_KEY]["interval"] == 10
        app.run()
        assert poll.call_count == 1
        _widget_by_key(app.button, "kimi_code_cancel_login_button").click().run()
        assert not app.exception
        assert kimi_login.FLOW_KEY not in app.session_state
        assert poll.call_count == 1


def test_kimi_login_does_not_prepare_links_on_other_settings_tabs():
    """打开素材设置时不申请无关的授权码。"""
    app_config = {
        key: value
        for key, value in config.app.items()
        if not key.startswith("kimi_code_")
    }
    app_config["llm_provider"] = "kimi_code"
    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="en")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(
            kimi_code_oauth,
            "request_device_code",
            side_effect=requests.exceptions.ConnectTimeout("test"),
        ) as issue,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "material"
        app.run()
        assert not app.exception
        issue.assert_not_called()


def test_provider_browsing_and_connection_test_do_not_switch_active_llm():
    app_config = dict(
        config.app,
        llm_provider="openai",
        openai_api_key="fake-openai-key",
        hiapi_api_key="fake-hiapi-key",
        hiapi_model_name="custom-hiapi-model",
    )
    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="en")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(llm, "test_connection", return_value=(True, "", 0.1)) as connection,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        assert not app.exception
        app.button(key="provider_manager_llm_item_hiapi").click().run()
        assert not app.exception
        assert app.session_state["settings_llm_browse"] == "hiapi"
        assert app_config["llm_provider"] == "openai"
        app.button(key="test_llm_connection_button").click().run()
        tested = connection.call_args.kwargs["app_config"]
        assert tested["llm_provider"] == "hiapi"
        assert tested["hiapi_model_name"] == "custom-hiapi-model"
        assert app_config["llm_provider"] == "openai"
        app.button(key="provider_manager_activate_llm_hiapi").click().run()
        assert not app.exception
        assert app_config["llm_provider"] == "hiapi"


def test_material_provider_browsing_does_not_change_active_source():
    app_config = dict(
        config.app,
        video_source="pexels",
        pixabay_api_keys=["fake-stock-key"],
    )
    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="en")),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "stock"
        app.run()
        assert not app.exception
        app.button(key="provider_manager_stock_video_item_pixabay").click().run()
        assert not app.exception
        assert app_config["video_source"] == "pexels"
        assert app.session_state["settings_material_providers"]["stock_video"] == "pixabay"
        app.button(key="provider_manager_activate_stock_video_pixabay").click().run()
        assert not app.exception
        assert app_config["video_source"] == "pixabay"


def test_browsing_groq_preserves_model_missing_from_remote_catalog():
    settings = dict(
        config.app,
        llm_provider="openai",
        groq_api_key="synthetic-groq-catalog-key",
        groq_base_url="https://groq-catalog.example/v1",
        groq_model_name="custom-existing-model",
    )
    with (
        patch.object(config, "app", settings),
        patch.object(config, "ui", dict(config.ui, language="en")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(requests, "get") as get,
    ):
        get.return_value.json.return_value = {
            "data": [{"id": "catalog-model"}],
        }
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        app.button(key="provider_manager_llm_item_groq").click().run()
        assert not app.exception
        model = app.selectbox(key="groq_model_name_select")
        assert model.value == "custom-existing-model"
        assert "catalog-model" in model.options
        assert settings["groq_model_name"] == "custom-existing-model"
        assert settings["llm_provider"] == "openai"
        model.select("catalog-model").run()
        assert not app.exception
        assert settings["groq_model_name"] == "catalog-model"
        assert settings["llm_provider"] == "openai"


def test_malformed_active_provider_model_does_not_break_main_page():
    app_config = dict(config.app, llm_provider="openai", openai_model_name=123)
    with (
        patch.object(config, "app", app_config),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60).run()
        assert not app.exception
        assert app.text_area(key="video_subject").value == ""
        assert app_config["openai_model_name"] == 123


def test_opening_provider_settings_does_not_rewrite_malformed_configuration():
    invalid = {
        "openai_api_key": ["legacy-key"],
        "openai_base_url": {"host": "invalid"},
        "openai_model_name": 123,
    }
    app_config = dict(config.app, llm_provider="openai", **invalid)
    with (
        patch.object(config, "app", app_config),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(openai_adapter, "OpenAI") as sdk,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()
        assert not app.exception
        assert {key: app_config[key] for key in invalid} == invalid
        _widget_by_key(app.button, "test_llm_connection_button").click().run()
        sdk.assert_not_called()
        assert any("openai_api_key" in str(item.value) for item in app.error)
        assert {key: app_config[key] for key in invalid} == invalid

        values = {
            "openai_api_key_input": "synthetic-key",
            "openai_base_url_custom_input": "https://gateway.example.invalid/v1",
            "openai_model_name_input": "synthetic-model",
        }
        for key, value in values.items():
            _widget_by_key(app.text_input, key).set_value(value).run()
            assert not app.exception
        assert app_config["openai_api_key"] == "synthetic-key"
        assert app_config["openai_base_url"] == "https://gateway.example.invalid/v1"
        assert app_config["openai_model_name"] == "synthetic-model"
