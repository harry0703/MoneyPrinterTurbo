"""WebUI wiring for useapi.net voices and background music."""

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from app.config import config
from app.providers.tts import useapi as useapi_tts
from app.services import useapi_music
from webui.features.audio import preview


ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"
I18N_DIR = ROOT_DIR / "webui" / "i18n"
CATALOG = [
    {"speaker_id": "voice_1", "name": "Narrator", "emotions": ["happy", "sad"]},
    {"speaker_id": "voice_2", "name": "Storyteller", "emotions": []},
]
MINIMAX_CATALOG = [
    {"voice_id": "mm_1", "name": "Deep Storyteller", "language": "English", "gender": "Male"},
    {"voice_id": "mm_2", "name": "Calm Guide", "language": "Italian", "gender": ""},
]
MUREKA_CATALOG = [
    {"voice_id": "101", "name": "Sarah", "language": "en"},
    {"voice_id": "102", "name": "Michael", "language": "en"},
]


def _translation(locale, key):
    data = json.loads((I18N_DIR / f"{locale}.json").read_text(encoding="utf-8"))
    return data["Translation"][key]


def _widgets(elements, key):
    return [
        item
        for item in elements
        if str(getattr(item, "key", "")) == key
        or str(getattr(item, "key", "")).startswith(f"{key}_")
    ]


def _widget(elements, key):
    found = _widgets(elements, key)
    assert found, f"widget not found: {key}"
    return found[0]


@contextmanager
def _page(
    token="tok-A", locale="en", catalog=CATALOG,
    minimax=MINIMAX_CATALOG, mureka=MUREKA_CATALOG, music_model="", **ui,
):
    """Run the WebUI on isolated settings; yields the app, its settings and the
    mocked Kling, MiniMax and Mureka catalog requests."""
    app_settings = dict(
        config.app, useapi_api_token=token, useapi_kling_tts_emotion="",
        useapi_music_model=music_model,
    )
    # A positive volume: earlier tests may leave a saved volume of 0, which
    # disables background music and hides its notices.
    ui_settings = {
        **config.ui, "voice_mode": "tts", "voice_name": "", "bgm_type": "",
        "bgm_volume": 0.2, **ui,
    }
    def _load(answer):
        return {"side_effect": answer} if callable(answer) else {"return_value": answer}

    load = _load(catalog)
    with (
        patch.object(config, "app", app_settings),
        patch.object(config, "ui", ui_settings),
        patch.object(config, "try_save_config", return_value=True),
        patch.dict("os.environ", {"USEAPI_TOKEN": ""}),
        patch.object(useapi_tts, "get_kling_voice_catalog", **load) as kling_catalog,
        patch.object(useapi_tts, "get_minimax_voice_catalog", **_load(minimax)) as minimax_catalog,
        patch.object(useapi_tts, "get_mureka_voice_catalog", **_load(mureka)) as mureka_catalog,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = locale
        app.session_state["voice_picker_native"] = True
        app.run()
        yield SimpleNamespace(
            app=app, settings=app_settings, ui=ui_settings, kling_catalog=kling_catalog,
            minimax_catalog=minimax_catalog, mureka_catalog=mureka_catalog,
        )
        assert [str(item.value) for item in app.exception] == []


def test_vids_voices_need_no_request_and_have_no_speed_setting():
    with _page(tts_server="useapi-vids") as page:
        voice_select = _widget(page.app.selectbox, "speech_synthesis_select_useapi-vids")
        assert len(voice_select.options) == 30
        assert _widget(page.app.selectbox, "voice_rate_select").disabled
        page.kling_catalog.assert_not_called()
        page.minimax_catalog.assert_not_called()
        page.mureka_catalog.assert_not_called()


def test_a_short_vids_voice_id_keeps_its_voice():
    with _page(tts_server="useapi-vids", voice_name="useapi-vids:Holt") as page:
        voice_select = _widget(page.app.selectbox, "speech_synthesis_select_useapi-vids")
        assert voice_select.value == "useapi-vids:Holt"
        assert len(voice_select.options) == 30
        assert page.ui["voice_name"] == "useapi-vids:Holt"


def test_kling_voices_load_once_and_offer_the_voice_emotions():
    with _page(tts_server="useapi-kling") as page:
        app = page.app
        page.kling_catalog.assert_called_once_with("tok-A")
        assert len(_widget(app.selectbox, "speech_synthesis_select_useapi-kling").options) == 2
        assert not _widget(app.selectbox, "voice_rate_select").disabled

        _widget(app.selectbox, "speech_synthesis_select_useapi-kling").set_value(
            "useapi-kling:voice_1:Narrator"
        ).run()
        emotion = _widget(app.selectbox, "useapi_kling_emotion_select_voice_1")
        assert emotion.options == ["Default", "happy", "sad"]
        emotion.set_value("happy").run()
        assert page.settings["useapi_kling_tts_emotion"] == "happy"

        # A voice without emotions clears a saved emotion it cannot use.
        _widget(app.selectbox, "speech_synthesis_select_useapi-kling").set_value(
            "useapi-kling:voice_2:Storyteller"
        ).run()
        assert not _widgets(app.selectbox, "useapi_kling_emotion_select_voice_2")
        assert page.settings["useapi_kling_tts_emotion"] == ""
        # The catalog is cached for the session, not reloaded on every rerun.
        page.kling_catalog.assert_called_once()


def test_a_failed_kling_catalog_keeps_the_voice_and_emotion_and_can_retry():
    saved = "useapi-kling:voice_1:Narrator"
    answers = iter([None, CATALOG])
    with _page(
        tts_server="useapi-kling", voice_name=saved, catalog=lambda _token: next(answers)
    ) as page:
        app = page.app
        page.settings["useapi_kling_tts_emotion"] = "sad"
        assert _translation("en", "Kling Voices Unavailable") in [
            str(item.value) for item in app.warning
        ]
        app.run()
        assert page.kling_catalog.call_count == 1
        assert page.ui["voice_name"] == saved
        assert page.settings["useapi_kling_tts_emotion"] == "sad"

        app.button(key="refresh_useapi_kling_voice_catalog").click().run()
        assert page.kling_catalog.call_count == 2
        assert page.ui["voice_name"] == saved
        assert page.settings["useapi_kling_tts_emotion"] == "sad"
        assert len(_widget(app.selectbox, "speech_synthesis_select_useapi-kling").options) == 2


def test_a_saved_voice_missing_from_a_complete_list_stays_selectable():
    saved = "useapi-kling:cloned_9:Mine"
    with _page(tts_server="useapi-kling", voice_name=saved) as page:
        options = _widget(page.app.selectbox, "speech_synthesis_select_useapi-kling").options
        assert len(options) == 3
        assert options[0] == "Mine"
        assert page.ui["voice_name"] == saved


def test_kling_without_a_token_makes_no_request_and_keeps_the_voice():
    saved = "useapi-kling:voice_1:Narrator"
    with _page(token="", tts_server="useapi-kling", voice_name=saved) as page:
        page.kling_catalog.assert_not_called()
        assert page.ui["voice_name"] == saved
        assert page.app.button(key="refresh_useapi_kling_voice_catalog").disabled


def test_the_settings_form_edits_the_shared_token():
    with _page(tts_server="azure-tts-v1") as page:
        app = page.app
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "tts"
        app.run()
        for provider in ("useapi-kling", "useapi-vids", "useapi-minimax", "useapi-mureka"):
            _widget(app.button, f"provider_manager_tts_item_{provider}").click().run()
            token_input = _widget(app.text_input, "useapi_tts_api_token_input")
            assert token_input.value == "tok-A"
            assert token_input.label == _translation("en", "useapi.net API Token")
            assert token_input.proto.type == token_input.proto.PASSWORD
        _widget(app.text_input, "useapi_tts_api_token_input").set_value(" tok-B ").run()
        assert page.settings["useapi_api_token"] == "tok-B"
        # Browsing a configuration never changes the active voice service.
        assert page.ui["tts_server"] == "azure-tts-v1"


@pytest.mark.parametrize("locale", ["en", "zh"])
def test_music_source_shows_prompt_model_and_credit_notice(locale):
    with _page(locale=locale, voice_mode="none", bgm_type="useapi") as page:
        app = page.app
        prompt = _widget(app.text_input, "useapi_music_prompt_input")
        assert prompt.label == _translation(locale, "useapi.net Music Prompt")
        prompt.set_value(" calm piano ").run()
        assert page.ui["useapi_music_prompt"] == "calm piano"
        model = _widget(app.selectbox, "useapi_music_model_select")
        assert model.options == list(useapi_music.MODELS.values())
        assert page.settings["useapi_music_model"] == "flowmusic:lyria-3.5"
        infos = [str(item.value) for item in app.info]
        assert _translation(locale, "useapi_music_credits.flowmusic") in infos
        model.set_value("flowmusic:lyria-3-pro").run()
        assert page.settings["useapi_music_model"] == "flowmusic:lyria-3-pro"


def test_the_prompt_field_limit_follows_the_selected_service_and_model():
    with _page(voice_mode="none", bgm_type="useapi") as page:
        app = page.app
        assert _widget(app.text_input, "useapi_music_prompt_input").max_chars == 2000
        model = _widget(app.selectbox, "useapi_music_model_select")
        for choice, limit in (
            ("acemusic:ace-step-1.5-xl", 512),
            ("acemusic:acemusic-v1", 1000),
            ("mureka:V9.5", 1000),
            ("minimax:music-3.0", 2000),
            ("tempolor:i4", 2000),
        ):
            model.set_value(choice).run()
            assert _widget(app.text_input, "useapi_music_prompt_input").max_chars == limit
            assert page.settings["useapi_music_model"] == choice
            model = _widget(app.selectbox, "useapi_music_model_select")


def test_a_saved_prompt_longer_than_the_new_limit_is_shortened_with_a_notice():
    with _page(voice_mode="none", bgm_type="useapi") as page:
        app = page.app
        _widget(app.text_input, "useapi_music_prompt_input").set_value("x" * 800).run()
        _widget(app.selectbox, "useapi_music_model_select").set_value(
            "acemusic:ace-step-1.5-xl"
        ).run()
        assert len(_widget(app.text_input, "useapi_music_prompt_input").value) == 512
        notice = _translation("en", "useapi.net Music Prompt Shortened").format(limit=512)
        assert notice in [str(item.value) for item in app.warning]


def test_every_music_service_has_a_credit_notice():
    for locale in ("en", "zh"):
        for service_id in useapi_music.SERVICES:
            assert _translation(locale, f"useapi_music_credits.{service_id}")


def test_music_connection_button_reports_the_account_count():
    with (
        patch.object(useapi_music, "test_connection", return_value=2),
        _page(voice_mode="none", bgm_type="useapi") as page,
    ):
        _widget(page.app.button, "test_useapi_music_connection_button").click().run()
        assert _translation("en", "useapi.net Music Connection Test Succeeded").format(
            service="Google Flow Music", count=2
        ) in [str(item.value) for item in page.app.success]


def test_music_without_a_token_warns():
    with _page(token="", voice_mode="none", bgm_type="useapi") as page:
        warnings = [str(item.value) for item in page.app.warning]
        assert _translation("en", "useapi.net Music Token Required") in warnings


def test_provider_tips_link_to_useapi_with_tracking_and_say_third_party():
    for locale in ("en", "zh"):
        for provider in ("useapi-kling", "useapi-vids", "useapi-minimax", "useapi-mureka"):
            tip = _translation(locale, f"tts_provider_tips.{provider}")
            assert "utm_source=moneyprinterturbo" in tip
            assert "useapi.net" in tip
            assert "unofficial" not in tip.lower()
        label = _translation(locale, "useapi.net API Token")
        assert "useapi.net/docs/start-here/setup-useapi?utm_source=moneyprinterturbo" in label
    assert "third-party" in _translation("en", "tts_provider_tips.useapi-kling")


def test_minimax_voices_are_read_once_from_the_account_and_speed_stays_enabled():
    with _page(tts_server="useapi-minimax") as page:
        app = page.app
        page.minimax_catalog.assert_called_once_with("tok-A")
        voice_select = _widget(app.selectbox, "speech_synthesis_select_useapi-minimax")
        assert len(voice_select.options) == 2
        assert not _widget(app.selectbox, "voice_rate_select").disabled
        voice_select.set_value("useapi-minimax:mm_2:Calm Guide (Italian)").run()
        assert page.ui["voice_name"] == "useapi-minimax:mm_2:Calm Guide (Italian)"
        page.minimax_catalog.assert_called_once()
        page.kling_catalog.assert_not_called()
        page.mureka_catalog.assert_not_called()


def test_mureka_voices_are_read_from_the_account_and_have_no_speed_setting():
    with _page(tts_server="useapi-mureka") as page:
        page.mureka_catalog.assert_called_once_with("tok-A")
        voice_select = _widget(page.app.selectbox, "speech_synthesis_select_useapi-mureka")
        assert len(voice_select.options) == 2
        assert _widget(page.app.selectbox, "voice_rate_select").disabled
        page.minimax_catalog.assert_not_called()


@pytest.mark.parametrize("service,saved,warning", [
    ("minimax", "useapi-minimax:mm_1:Deep Storyteller (English)-Male",
     "useapi.net MiniMax Voices Unavailable"),
    ("mureka", "useapi-mureka:101:Sarah (en)", "useapi.net Mureka Voices Unavailable"),
])
def test_a_failed_voice_read_keeps_the_saved_voice_and_can_retry(service, saved, warning):
    answers = iter([None, MINIMAX_CATALOG if service == "minimax" else MUREKA_CATALOG])
    with _page(
        tts_server=f"useapi-{service}", voice_name=saved,
        **{service: lambda _token: next(answers)},
    ) as page:
        app = page.app
        catalog = getattr(page, f"{service}_catalog")
        assert _translation("en", warning) in [str(item.value) for item in app.warning]
        assert catalog.call_count == 1
        assert page.ui["voice_name"] == saved
        app.button(key=f"refresh_useapi_{service}_voice_catalog").click().run()
        assert catalog.call_count == 2
        assert page.ui["voice_name"] == saved
        select = _widget(app.selectbox, f"speech_synthesis_select_useapi-{service}")
        assert len(select.options) == 2


@pytest.mark.parametrize("service", ["minimax", "mureka"])
def test_new_voice_services_without_a_token_make_no_request(service):
    saved = f"useapi-{service}:101:Saved"
    with _page(token="", tts_server=f"useapi-{service}", voice_name=saved) as page:
        getattr(page, f"{service}_catalog").assert_not_called()
        assert page.ui["voice_name"] == saved
        assert page.app.button(key=f"refresh_useapi_{service}_voice_catalog").disabled


def test_an_unavailable_music_model_stays_selected_until_the_user_picks_another():
    retired = "mureka:retired-model"
    with _page(voice_mode="none", bgm_type="useapi", music_model=retired) as page:
        app = page.app
        error = _translation("en", "useapi.net Music Model Unavailable").format(model=retired)
        for _ in range(2):
            model = _widget(app.selectbox, "useapi_music_model_select")
            assert model.value == retired
            assert model.options[0] == _translation(
                "en", "useapi.net Music Model Unavailable Option"
            ).format(model=retired)
            assert page.settings["useapi_music_model"] == retired
            assert error in [str(item.value) for item in app.error]
            assert not _widgets(app.checkbox, "useapi_music_confirm_charge")
            assert _widget(app.button, "test_useapi_music_connection_button").disabled
            app.run()

        _widget(app.selectbox, "useapi_music_model_select").set_value("mureka:V9.5").run()
        assert page.settings["useapi_music_model"] == "mureka:V9.5"
        assert error not in [str(item.value) for item in app.error]
        app.run()
        assert _widget(app.selectbox, "useapi_music_model_select").options == list(
            useapi_music.MODELS.values()
        )
        assert not _widget(app.checkbox, "useapi_music_confirm_charge").value


def test_an_unavailable_music_model_does_not_shorten_the_saved_prompt():
    with _page(
        voice_mode="none", bgm_type="useapi", music_model="mureka:retired-model",
        useapi_music_prompt="x" * 1500,
    ) as page:
        assert len(_widget(page.app.text_input, "useapi_music_prompt_input").value) == 1500


def test_music_confirmation_resets_with_the_model_video_count_and_account():
    with _page(voice_mode="none", bgm_type="useapi") as page:
        app = page.app

        def confirmation():
            return _widget(app.checkbox, "useapi_music_confirm_charge")

        assert not confirmation().value
        confirmation().check().run()
        app.run()
        assert confirmation().value

        _widget(app.selectbox, "useapi_music_model_select").set_value("mureka:V9.5").run()
        assert not confirmation().value
        confirmation().check().run()
        _widget(app.selectbox, "video_count_select").set_value(2).run()
        assert not confirmation().value
        assert "2 Mureka" in confirmation().label
        confirmation().check().run()
        page.settings["useapi_api_token"] = "tok-B"
        app.run()
        assert not confirmation().value


def test_free_or_silent_music_shows_no_confirmation():
    with _page(
        voice_mode="none", bgm_type="useapi", music_model="acemusic:ace-step-1.5-xl"
    ) as page:
        assert not _widgets(page.app.checkbox, "useapi_music_confirm_charge")
    with _page(voice_mode="none", bgm_type="useapi", bgm_volume=0.0) as page:
        assert not _widgets(page.app.checkbox, "useapi_music_confirm_charge")


def test_a_paid_voice_preview_waits_for_confirmation():
    with (
        patch.object(preview, "synthesize_voice_preview", return_value=None) as synthesize,
        _page(tts_server="useapi-vids", voice_name="useapi-vids:Holt") as page,
    ):
        app = page.app

        def confirmation():
            return _widget(app.checkbox, "useapi_voice_confirm_charge")

        assert _widget(app.button, "play_voice_button").disabled
        assert _widget(app.button, "generate_full_voiceover_preview_button").disabled
        confirmation().check().run()
        assert not _widget(app.button, "play_voice_button").disabled
        _widget(app.button, "play_voice_button").click().run()
        synthesize.assert_called_once()

        voice_select = _widget(app.selectbox, "speech_synthesis_select_useapi-vids")
        voice_select.set_value(useapi_tts.get_vids_voices()[0]).run()
        assert not confirmation().value
        assert _widget(app.button, "play_voice_button").disabled
        confirmation().check().run()
        _widget(app.selectbox, "video_count_select").set_value(2).run()
        assert not confirmation().value
        confirmation().check().run()
        # The account changes while the button is still enabled on the page.
        page.settings["useapi_api_token"] = "tok-B"
        _widget(app.button, "play_voice_button").click().run()
        synthesize.assert_called_once()
        assert not confirmation().value


def test_a_free_kling_voice_preview_needs_no_confirmation():
    with _page(tts_server="useapi-kling", voice_name="useapi-kling:voice_1:Narrator") as page:
        assert not _widgets(page.app.checkbox, "useapi_voice_confirm_charge")
        assert not _widget(page.app.button, "play_voice_button").disabled
