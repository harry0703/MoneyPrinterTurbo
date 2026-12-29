"""验证文生视频模型切换会撤销先前的付费确认。"""

from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from app.config import config
from app.services import (
    beatapi_video, hiapi_video, hotapi_video, imagineart_video, loopling_video, lxmone_video, martllm_video,
    material_billing, modelflare_video, pixelrouter_video, yir_video,
)

WEBUI = Path(__file__).resolve().parents[2] / "webui" / "Main.py"


def _widget_by_key(elements, key):
    return next(
        item for item in elements
        if item.key == key or str(item.key).startswith(f"{key}_")
    )


@pytest.mark.parametrize(
    "source, service, new_model, seconds",
    [
        ("modelflare", modelflare_video, "kling-3.0-turbo", 5),
        ("hiapi", hiapi_video, "ltx-2.5-fast/text-to-video", 4),
        ("hotapi", hotapi_video, "seedance-2.6-flash-spicy/text-to-video", 4),
        ("yir", yir_video, "minimax/minimax-h3", 6),
        ("pixelrouter", pixelrouter_video, "bytedance/seedance-2-5", 5),
        ("martllm", martllm_video, "pixverse/pixverse-v6", 5),
        ("imagineart", imagineart_video, "kling-2.6-pro", 5),
        ("loopling", loopling_video, "seedance-2.6", 5),
        ("beatapi", beatapi_video, "kling-v4-flash", 5),
        ("lxmone", lxmone_video, "seedance-2.6", 5),
    ],
)
def test_model_change_requires_fresh_confirmation(source, service, new_model, seconds):
    settings = {
        **config.app,
        "llm_provider": "openai",
        "video_source": "pexels",
        ("yir_api_key" if source == "yir"
         else f"{source}_api_key" if source in {"imagineart", "loopling", "lxmone"}
         else f"{source}_video_api_key"): "synthetic-webui-key",
        f"{source}_video_model": service.DEFAULT_MODEL,
    }
    if source == "pixelrouter":
        settings["pixelrouter_api_key"] = "pr_test_" + "0" * 48
    if source == "martllm":
        settings["martllm_api_key"] = "mart_synthetic"
    with (
        patch.object(config, "app", settings),
        patch.object(config, "ui", dict(config.ui, voice_mode="none")),
        patch.object(config, "try_save_config", return_value=True),
        patch("app.services.webui_task.submit_generation") as submit_generation,
    ):
        app = AppTest.from_file(str(WEBUI), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.run()
        _widget_by_key(app.text_area, "video_subject").set_value("A paper kite").run()
        _widget_by_key(app.text_area, "video_script").set_value("A kite passes over the sea.").run()
        _widget_by_key(app.text_area, "video_terms").set_value("kite, sea").run()
        app.session_state["video_source_select_en"] = source
        app.run()

        confirmation_key = f"{source}_confirm_charge"
        _widget_by_key(app.checkbox, confirmation_key).check().run()
        _widget_by_key(app.selectbox, f"{source}_video_model_select").select(new_model).run()
        assert _widget_by_key(app.checkbox, confirmation_key).value is False
        _widget_by_key(app.button, "generate_video_button").click().run()
        submit_generation.assert_not_called()
        label = "pixel router" if source == "pixelrouter" else source
        assert any(f"confirm the {label}" in str(error.value).lower() for error in app.error)

        _widget_by_key(app.checkbox, confirmation_key).check().run()
        _widget_by_key(app.button, "generate_video_button").click().run()
        assert [str(error.value) for error in app.exception] == []
        submit_generation.assert_called_once()
        arguments = submit_generation.call_args.kwargs
        assert arguments["params"].video_source == source
        assert arguments["params"].video_clip_duration == seconds
        expected_settings = service.video_settings(settings)
        if source in {"hiapi", "hotapi"}:
            assert arguments[f"{source}_video_settings"] == expected_settings
        elif source in {"loopling", "lxmone"}:
            assert arguments["material_charge_signature"] == material_billing.charge_signature(source, settings)
        else:
            assert arguments[f"{source}_charge_signature"] == expected_settings.charge_signature()
        assert "synthetic-webui-key" not in repr(arguments)


def test_unknown_saved_model_requires_an_explicit_replacement():
    settings = {
        **config.app,
        "llm_provider": "openai",
        "video_source": "modelflare",
        "modelflare_video_api_key": "synthetic-webui-key",
        "modelflare_video_model": "unavailable-model",
    }
    with (
        patch.object(config, "app", settings),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.run()
        assert not app.exception
        assert settings["modelflare_video_model"] == "unavailable-model"
        assert not any(item.key == "modelflare_confirm_charge" for item in app.checkbox)
        assert any("unsupported modelflare" in str(item.value).lower() for item in app.caption)

        _widget_by_key(app.selectbox, "modelflare_video_model_select").select(modelflare_video.DEFAULT_MODEL).run()
        assert not app.exception
        assert settings["modelflare_video_model"] == modelflare_video.DEFAULT_MODEL
        assert _widget_by_key(app.checkbox, "modelflare_confirm_charge").value is False
