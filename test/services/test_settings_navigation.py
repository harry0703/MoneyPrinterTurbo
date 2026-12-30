"""Settings navigation must preserve real form values and task selections."""

from contextlib import contextmanager
import json
from pathlib import Path
import re
import threading
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from streamlit.testing.v1 import AppTest

from app.config import config
from app.providers.tts import azure
from app.services import chatgpt_oauth, codex_models, codex_oauth, llm

ROOT = Path(__file__).resolve().parents[2]
FIELDS = {
    "pexels": ("stock_video", "pexels_api_keys_input"),
    "pixabay": ("stock_video", "pixabay_api_keys_input"),
    "coverr": ("stock_video", "coverr_api_keys_input"),
    "aigei": ("stock_video", "aigei_api_key_input"),
    "metaso_minimax": ("ai_video", "metaso_minimax_api_key_input"),
    "ofox": ("ai_video", "ofox_api_key_input"),
    "loomloom": ("ai_video", "loomloom_api_token_input"),
    "volcengine_seedance": ("ai_video", "volcengine_seedance_api_key_input"),
    "modelflare": ("ai_video", "modelflare_video_api_key_input"),
    "hiapi": ("ai_video", "hiapi_video_api_key_input"),
    "jalapeno": ("ai_video", "jalapeno_video_api_key_input"),
    "hotapi": ("ai_video", "hotapi_video_api_key_input"),
    "infistar": ("ai_video", "infistar_video_api_key_input"),
    "wavespeed": ("ai_video", "wavespeed_api_keys_input"),
    "muapi": ("ai_video", "muapi_api_key_input"),
    "comfyui_wan": ("ai_video", "comfyui_wan_base_url_input"),
    "useapi": ("ai_video", "useapi_api_token_input"),
    "yir": ("ai_video", "yir_api_key_input"),
    "pixelrouter": ("ai_video", "pixelrouter_api_key_input"),
    "martllm": ("ai_video", "martllm_api_key_input"),
    "imagineart": ("ai_video", "imagineart_api_key_input"),
    "loopling": ("ai_video", "loopling_api_key_input"),
    "beatapi": ("ai_video", "beatapi_video_api_key_input"),
    "studiorouter": ("ai_video", "studiorouter_api_key_input"),
    "openai_image": ("ai_image", "openai_image_base_url_input"),
    "codex_image": ("ai_image", "codex_image_timeout_input"),
    "useapi_image": ("ai_image", "useapi_image_api_token_input"),
    "clipcloud_image": ("ai_image", "clipcloud_api_key_input"),
    "fooocus": ("ai_image", "fooocus_comfyui_address_input"),
}


@contextmanager
def settings_app(
    target=None,
    *,
    provider=None,
    locale="en",
    codex_connected=True,
    claude_available=False,
    **overrides,
):
    settings = dict(
        llm_provider="openai_codex",
        openai_codex_model_name="text-model",
        codex_image_model_name="image-model",
        video_source="pexels",
        script_generation_backend="llm",
        pexels_api_keys=["initial-pexels"],
        pixabay_api_keys=["initial-pixabay"],
        loomloom_api_token="synthetic-loomloom",
    )
    settings.update(overrides)
    catalog = codex_models.Catalog(
        (codex_models.Model("text-model", "Text model"),), time.time()
    )
    with (
        patch.object(config, "app", settings),
        patch.object(config, "ui", dict(config.ui, language=locale)),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(config, "save_config"),
        patch(
            "webui.settings.provider_readiness.shutil.which",
            return_value="synthetic-claude" if claude_available else None,
        ),
        patch.object(codex_models, "get_catalog", return_value=catalog) as models,
        patch.object(codex_oauth, "account_status", return_value=codex_connected),
        patch.object(chatgpt_oauth, "account_status", return_value=False),
        patch.object(codex_oauth, "request_device_code") as login,
        patch.object(
            azure, "get_all_azure_voices", return_value=["en-US-JennyNeural-Female"]
        ),
    ):
        app = AppTest.from_file(str(ROOT / "webui/Main.py"), default_timeout=60)
        app.session_state["ui_language"] = locale
        app.session_state["settings_dialog_open"] = True
        if target:
            app.session_state["settings_dialog_target_tab"] = target
        if provider:
            group = FIELDS[provider][0]
            app.session_state["settings_material_group"] = group
            app.session_state["settings_material_providers"] = {group: provider}
        yield app, settings, models, login


def run(app):
    app.run()
    assert not app.exception, [str(item.value) for item in app.exception]


def test_manager_can_activate_claude_from_default_cli_on_path():
    with settings_app(claude_available=True) as (app, settings, _, login):
        run(app)
        app.button(key="provider_manager_llm_item_claude_code").click()
        run(app)
        assert settings["llm_provider"] == "openai_codex"
        app.button(key="provider_manager_activate_llm_claude_code").click()
        run(app)
        assert settings["llm_provider"] == "claude_code"
        login.assert_not_called()


def test_claude_installation_does_not_imply_configuration():
    with settings_app(claude_available=True) as (app, settings, _, _):
        with patch.object(llm, "test_connection", return_value=(True, "", 0.1)) as probe:
            run(app)
            app.button(key="provider_manager_llm_item_claude_code").click()
            run(app)
            probe.assert_not_called()
            assert any("Installed · unverified" in str(c.value) for c in app.caption)
            app.button(key="test_llm_connection_button").click()
            run(app)
            probe.assert_called_once()
            assert probe.call_args.kwargs["app_config"]["llm_provider"] == "claude_code"
            assert any("Configured" in str(c.value) for c in app.caption)
            assert not any("Installed · unverified" in str(c.value) for c in app.caption)
            assert settings["llm_provider"] == "openai_codex"
            probe.return_value = (False, "synthetic error", 0.1)
            app.button(key="test_llm_connection_button").click()
            run(app)
            assert any("Installed · unverified" in str(c.value) for c in app.caption)
            assert settings["llm_provider"] == "openai_codex"


def test_default_settings_tab_and_legacy_general_state():
    with settings_app(llm_provider="openai") as (app, settings, models, login):
        app.session_state["settings_active_tab"] = "general"
        app.session_state["settings_dialog_tabs_en"] = "General"
        run(app)
        assert app.session_state["settings_dialog_tabs_en"] == "LLM Settings"
        assert app.session_state["settings_active_tab"] == "llm"
        assert not any(str(x.key).startswith("settings_general_") for x in app.button)
        assert not set(field for _, field in FIELDS.values()) & {x.key for x in app.text_input}
        assert settings["llm_provider"] == "openai"
        assert settings["video_source"] == "pexels"
        models.assert_not_called()
        login.assert_not_called()


def assert_material_sections(app, locale):
    group = app.session_state["settings_material_group"]
    options = [provider for provider, (g, _) in FIELDS.items() if g == group]
    prefix = f"provider_manager_{group}_item_"
    buttons = [
        str(item.key).removeprefix(prefix)
        for item in app.button if str(item.key).startswith(prefix)
    ]
    assert buttons == options
    assert not any(
        str(item.key).startswith("settings_material_provider_") for item in app.selectbox
    )
    provider = app.session_state["settings_material_providers"][group]
    assert provider in options
    present = {x.key for x in app.text_input}
    assert FIELDS[provider][1] in present
    assert not ({field for p, (_, field) in FIELDS.items() if p != provider} & present)
    return dict(app.session_state["settings_material_providers"])


@pytest.mark.parametrize("provider", FIELDS)
def test_only_selected_provider_in_active_material_category_is_rendered(provider):
    group, field = FIELDS[provider]
    target = {"stock_video": "stock", "ai_video": "video", "ai_image": "image"}[group]
    with settings_app(target, provider=provider) as (app, settings, models, login):
        run(app)
        assert assert_material_sections(app, "en")[group] == provider
        assert field in {x.key for x in app.text_input}
        assert settings["video_source"] == "pexels"
        assert settings["llm_provider"] == "openai_codex"
        login.assert_not_called()
        if provider != "codex_image":
            models.assert_not_called()


@pytest.mark.parametrize(
    "target,group",
    [("stock", "stock_video"), ("video", "ai_video"), ("image", "ai_image")],
)
def test_contextual_navigation_opens_selected_category_without_activation(target, group):
    with settings_app(target) as (app, settings, _, _):
        run(app)
        assert app.session_state["settings_material_group"] == group
        assert_material_sections(app, "en")
        assert settings["video_source"] == "pexels"
        assert settings["llm_provider"] == "openai_codex"


@pytest.mark.parametrize(
    ("locale", "key_label", "library_label"),
    (
        ("zh", "获取 API 密钥", "查看素材库"),
        ("en", "Get API key", "Browse asset library"),
    ),
)
def test_aigei_settings_displays_two_tracked_links_once_in_guide(
    locale, key_label, library_label
):
    with settings_app("material", video_source="aigei", locale=locale) as (app, _, _, _):
        run(app)
        rows = [
            item.value for item in app.markdown
            if f"[{key_label}]" in item.value or f"[{library_label}]" in item.value
        ]
        assert len(rows) == 2
        assert "[" not in app.text_input(key="aigei_api_key_input").label
        links = {
            label: urlsplit(url)
            for label, url in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", "\n".join(rows))
        }
        for label, path, content in (
            (key_label, "/open/console/apikey", "api_key"),
            (library_label, "/", "asset_library"),
        ):
            url = links[label]
            assert (url.scheme, url.netloc, url.path) == ("https", "www.aigei.com", path)
            assert parse_qs(url.query) == {
                "utm_source": ["webui"],
                "utm_medium": ["sponsorship"],
                "utm_campaign": ["moneyprinterturbo"],
                "utm_content": [content],
            }


def test_changing_aigei_key_resets_charge_confirmation():
    with settings_app("material", video_source="aigei", aigei_api_key="first-key") as (
        app, settings, _, _,
    ):
        run(app)
        app.checkbox(key="aigei_confirm_charge").check()
        run(app)
        assert app.checkbox(key="aigei_confirm_charge").value

        app.text_input(key="aigei_api_key_input").set_value("second-key")
        run(app)
        assert settings["aigei_api_key"] == "second-key"
        assert not app.checkbox(key="aigei_confirm_charge").value


def test_final_password_edit_is_saved_before_same_event_hides_provider():
    with settings_app("stock", provider="pexels") as (app, settings, _, _):
        run(app)
        app.text_input(key="pexels_api_keys_input").set_value(" final key ")
        app.button(key="provider_manager_stock_video_item_pixabay").click()
        run(app)
        assert settings["pexels_api_keys"] == ["finalkey"]
        assert settings["pixabay_api_keys"] == ["initial-pixabay"]
        app.button(key="provider_manager_stock_video_item_pexels").click()
        run(app)
        assert app.text_input(key="pexels_api_keys_input").value == "finalkey"


def test_final_image_url_edit_is_saved_before_switching_provider():
    with settings_app("image", provider="openai_image") as (app, settings, _, _):
        run(app)
        app.text_input(key="openai_image_base_url_input").set_value(
            " https://images.example/v1 "
        )
        app.button(key="provider_manager_ai_image_item_codex_image").click()
        run(app)
        assert settings["openai_image_base_url"] == "https://images.example/v1"
        app.button(key="provider_manager_ai_image_item_openai_image").click()
        run(app)
        assert (
            app.text_input(key="openai_image_base_url_input").value
            == "https://images.example/v1"
        )


def test_final_material_edit_survives_interface_and_reopening():
    with settings_app("stock", provider="pexels") as (app, settings, _, _):
        run(app)
        app.text_input(key="pexels_api_keys_input").set_value("final-before-general")
        app.session_state["settings_dialog_target_tab"] = "interface"
        run(app)
        assert settings["pexels_api_keys"] == ["final-before-general"]
        assert not {field for _, field in FIELDS.values()} & {
            item.key for item in app.text_input
        }
        app.session_state["settings_dialog_target_tab"] = "stock"
        run(app)
        assert (
            app.text_input(key="pexels_api_keys_input").value == "final-before-general"
        )
        assert settings["video_source"] == "pexels"


def test_switching_categories_preserves_final_edits():
    with settings_app("video", provider="metaso_minimax") as (app, settings, _, _):
        run(app)
        app.text_input(key="metaso_minimax_api_key_input").set_value("final-video-key")
        app.session_state["settings_dialog_target_tab"] = "image"
        run(app)
        app.text_input(key="openai_image_base_url_input").set_value(
            " https://images.example/v1 "
        )
        app.session_state["settings_dialog_target_tab"] = "stock"
        run(app)
        app.text_input(key="pexels_api_keys_input").set_value("final-stock-key")
        app.session_state["settings_dialog_target_tab"] = "video"
        run(app)
        app.button(key="provider_manager_ai_video_item_muapi").click()
        run(app)
        assert settings["metaso_minimax_api_key"] == "final-video-key"
        assert settings["openai_image_base_url"] == "https://images.example/v1"
        assert settings["pexels_api_keys"] == ["final-stock-key"]
        assert assert_material_sections(app, "en") == {
            "ai_video": "muapi",
            "ai_image": "openai_image",
            "stock_video": "pexels",
        }
        assert settings["video_source"] == "pexels"


def test_final_manual_model_edit_survives_navigation_away_from_llm():
    with settings_app("llm") as (app, settings, models, _):
        models.side_effect = codex_models.CatalogError()
        run(app)
        app.text_input(key="openai_codex_model_name_input").set_value(
            "custom-responses-model"
        )
        app.session_state["settings_dialog_target_tab"] = "interface"
        run(app)
        assert settings["openai_codex_model_name"] == "custom-responses-model"
        app.session_state["settings_dialog_target_tab"] = "llm"
        run(app)
        assert (
            app.text_input(key="openai_codex_model_name_input").value
            == "custom-responses-model"
        )


def test_provider_memory_and_other_sections_survive_tabs_and_language_changes():
    with settings_app("stock", provider="pixabay") as (app, settings, _, _):
        run(app)
        app.session_state["settings_dialog_target_tab"] = "video"
        run(app)
        app.button(key="provider_manager_ai_video_item_muapi").click()
        run(app)
        selected = assert_material_sections(app, "en")
        assert selected == {"ai_video": "muapi", "stock_video": "pixabay"}
        assert settings["video_source"] == "pexels"
        app.session_state["settings_dialog_target_tab"] = "interface"
        run(app)
        app.session_state["settings_dialog_target_tab"] = "video"
        run(app)
        assert assert_material_sections(app, "en") == selected
        app.selectbox(key="top_language_code_selector").select("es")
        run(app)
        assert assert_material_sections(app, "es") == selected
        app.session_state["settings_dialog_target_tab"] = "image"
        run(app)
        app.button(key="provider_manager_ai_image_item_codex_image").click()
        run(app)
        assert assert_material_sections(app, "es") == {
            **selected, "ai_image": "codex_image",
        }
        assert settings["video_source"] == "pexels"
        assert app.session_state["video_source_select_es"] == "pexels"
        assert settings["llm_provider"] == "openai_codex"


def test_contextual_material_access_uses_active_source_instead_of_old_navigation():
    with settings_app("material", provider="muapi", video_source="codex_image") as (
        app,
        _,
        _,
        _,
    ):
        run(app)
        assert app.session_state["settings_material_group"] == "ai_image"
        assert assert_material_sections(app, "en")["ai_image"] == "codex_image"


def test_pending_values_survive_hidden_widgets_while_task_holds_configuration():
    with settings_app("stock", provider="pexels") as (app, settings, _, _):
        run(app)
        entered, release = threading.Event(), threading.Event()

        def worker():
            with config.runtime_config_lock():
                entered.set()
                release.wait(30)

        thread = threading.Thread(target=worker)
        thread.start()
        assert entered.wait(5)
        try:
            app.text_input(key="pexels_api_keys_input").set_value("pending-key")
            app.button(key="provider_manager_stock_video_item_pixabay").click()
            run(app)
            assert settings["pexels_api_keys"] == ["initial-pexels"]
            assert config.snapshot_config_with_pending(settings)["pexels_api_keys"] == [
                "pending-key"
            ]
            app.button(key="provider_manager_stock_video_item_pexels").click()
            run(app)
            assert app.text_input(key="pexels_api_keys_input").value == "pending-key"
        finally:
            release.set()
            thread.join(5)
            with config.runtime_config_lock():
                config._flush_pending_config_locked(suppress_save_errors=False)
        assert settings["pexels_api_keys"] == ["pending-key"]


GENERAL_CONFIGURATION = {
    "openai_api_key": "synthetic-openai",
    "anthropic_api_key": "synthetic-anthropic",
    "metaso_minimax_api_key": "synthetic-video",
    "ofox_api_key": "synthetic-ofox",
    "openai_image_base_url": "https://images.example/v1",
    "openai_image_model": "local-image",
}


@pytest.mark.parametrize(
    "section,provider",
    [
        ("llm", "openai"), ("llm", "anthropic"),
        ("ai_video", "ofox"), ("ai_image", "openai_image"),
        ("stock_video", "pixabay"),
    ],
)
def test_manager_browsing_and_explicit_activation(section, provider):
    target = {"llm": "llm", "ai_video": "video", "ai_image": "image", "stock_video": "stock"}[section]
    with settings_app(target, **GENERAL_CONFIGURATION) as (app, settings, _, login):
        run(app)
        app.button(key=f"provider_manager_{section}_item_{provider}").click()
        run(app)
        assert settings["llm_provider"] == "openai_codex"
        assert settings["video_source"] == "pexels"
        app.button(key=f"provider_manager_activate_{section}_{provider}").click()
        run(app)
        if section == "llm":
            assert settings["llm_provider"] == provider
            assert settings["video_source"] == "pexels"
        else:
            assert settings["video_source"] == provider
            assert settings["llm_provider"] == "openai_codex"
            assert app.session_state["video_source_select_en"] == provider
        login.assert_not_called()


def test_search_filters_without_switching_current_provider():
    with settings_app("llm", llm_provider="openai", **GENERAL_CONFIGURATION) as (
        app, settings, _, _,
    ):
        run(app)
        search = app.text_input(key="provider_manager_llm_search")
        search.set_value("hiapi")
        run(app)
        assert [
            str(b.key) for b in app.button
            if str(b.key).startswith("provider_manager_llm_item_")
        ] == ["provider_manager_llm_item_hiapi"]
        assert app.session_state["settings_llm_browse"] == "openai"
        assert settings["llm_provider"] == "openai"
        app.text_input(key="provider_manager_llm_search").set_value("")
        run(app)
        assert app.button(key="provider_manager_llm_item_openai")


def test_configured_filter_navigates_without_activating_and_resets_on_open():
    with settings_app("llm", llm_provider="moonshot", **GENERAL_CONFIGURATION) as (
        app, settings, _, _,
    ):
        run(app)
        filter_key = "provider_manager_llm_filter_en"
        assert app.segmented_control(key=filter_key).value == "all"
        app.segmented_control(key=filter_key).select("configured")
        run(app)
        selected = app.session_state["settings_llm_browse"]
        assert selected != "moonshot"
        assert app.button(key=f"provider_manager_llm_item_{selected}")
        assert settings["llm_provider"] == "moonshot"
        assert not any(c.value == "Configured" for c in app.caption)
        assert not any("outside these results" in str(c.value) for c in app.caption)
        app.text_input(key="provider_manager_llm_search").set_value("no-such-provider")
        run(app)
        assert app.session_state["settings_llm_browse"] == selected
        assert settings["llm_provider"] == "moonshot"
        app.session_state["settings_dialog_open"] = False
        run(app)
        app.button(key="open_settings_dialog_button").click()
        run(app)
        assert app.segmented_control(key=filter_key).value == "all"
        assert app.text_input(key="provider_manager_llm_search").value == ""
        assert settings["llm_provider"] == "moonshot"


def test_material_configured_filter_navigates_without_activating():
    with settings_app("stock", provider="coverr") as (app, settings, _, _):
        run(app)
        app.segmented_control(key="provider_manager_stock_video_filter_en").select(
            "configured"
        )
        run(app)
        assert app.session_state["settings_material_providers"]["stock_video"] == "pexels"
        assert settings["video_source"] == "pexels"


def test_activation_survives_pending_configuration_lock():
    with settings_app("stock", provider="pixabay") as (app, settings, _, _):
        run(app)
        entered, release = threading.Event(), threading.Event()

        def worker():
            with config.runtime_config_lock():
                entered.set()
                release.wait(30)

        thread = threading.Thread(target=worker)
        thread.start()
        assert entered.wait(5)
        try:
            app.button(key="provider_manager_activate_stock_video_pixabay").click()
            run(app)
            assert settings["video_source"] == "pexels"
            assert config.snapshot_config_with_pending(settings)["video_source"] == "pixabay"
            assert app.session_state["video_source_select_en"] == "pixabay"
            app.selectbox(key="top_language_code_selector").select("es")
            run(app)
            assert app.session_state["video_source_select_es"] == "pixabay"
            app.session_state["settings_dialog_open"] = False
            run(app)
            assert config.snapshot_config_with_pending(settings)["video_source"] == "pixabay"
            app.session_state["settings_dialog_open"] = True
            app.session_state["settings_dialog_target_tab"] = "stock"
            run(app)
            assert assert_material_sections(app, "es")["stock_video"] == "pixabay"
        finally:
            release.set()
            thread.join(5)
            with config.runtime_config_lock():
                config._flush_pending_config_locked(suppress_save_errors=False)
        run(app)
        assert settings["video_source"] == "pixabay"


@pytest.mark.parametrize(
    "locale", sorted(p.stem for p in (ROOT / "webui/i18n").glob("*.json"))
)
def test_new_navigation_translations_are_present(locale):
    translations = json.loads(
        (ROOT / f"webui/i18n/{locale}.json").read_text(encoding="utf-8")
    )["Translation"]
    english = json.loads((ROOT / "webui/i18n/en.json").read_text(encoding="utf-8"))["Translation"]
    for key in (
        "LLM Settings Tab", "Material API Tab", "Provider Search",
        "Provider Configured", "Provider Make Active", "Provider Configuration Changed",
    ):
        assert translations.get(key, english.get(key, "")).strip()


@pytest.mark.parametrize("locale", ["en", "zh"])
@pytest.mark.parametrize(
    ("base_url", "expected_model"),
    [
        # A custom gateway may still serve the retired ID: keep what was typed.
        ("http://127.0.0.1:8080/v1", "minimax/minimax-m3:free"),
        # Blank or official Base URL: the retired ID migrates to the default.
        ("", "openrouter/free"),
        ("https://openrouter.ai/api/v1", "openrouter/free"),
    ],
)
def test_openrouter_retired_model_migrates_only_on_the_official_endpoint(
    locale, base_url, expected_model
):
    with settings_app(
        "llm",
        locale=locale,
        llm_provider="openrouter",
        openrouter_api_key="synthetic-openrouter",
        openrouter_base_url=base_url,
        openrouter_model_name="minimax/minimax-m3:free",
    ) as (app, settings, _, _):
        run(app)
        assert app.text_input(key="openrouter_model_name_input").value == expected_model
        # A refresh must not rewrite the model on its own.
        run(app)
        assert app.text_input(key="openrouter_model_name_input").value == expected_model
