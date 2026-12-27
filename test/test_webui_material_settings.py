"""Regression tests for material settings without contacting providers."""

from streamlit.testing.v1 import AppTest

from webui.settings import material


def _show_openai_image_settings(settings):
    from webui.settings.material import render_material_image_settings

    render_material_image_settings("openai_image", settings, tr=str)


def _show_pixabay_settings():
    from webui.settings.material import render_material_library_settings

    render_material_library_settings("pixabay", {}, tr=str)


def test_openai_image_examples_are_never_saved_as_defaults(monkeypatch):
    writes = {}
    monkeypatch.setattr(
        material,
        "_set_runtime_config",
        lambda section, key, value: writes.__setitem__(key, value),
    )
    monkeypatch.setattr(material, "_get_material_api_keys", lambda key: "")
    app = AppTest.from_function(_show_openai_image_settings, args=({},)).run()
    assert not app.exception
    for key, placeholder in (
        ("openai_image_base_url", "https://api.openai.com/v1"),
        ("openai_image_model", "gpt-image-2"),
    ):
        text = app.text_input(key=f"{key}_input")
        assert text.proto.placeholder == placeholder
        assert text.value == ""
        assert writes[key] == ""
    assert writes["openai_image_api_keys"] == []


def test_stock_provider_can_clear_a_legacy_single_key(monkeypatch):
    writes = {}
    monkeypatch.setattr(
        material.config,
        "snapshot_config_with_pending",
        lambda section: {"pixabay_api_keys": "synthetic-stock-key"},
    )
    monkeypatch.setattr(
        material,
        "_set_runtime_config",
        lambda section, key, value: writes.__setitem__(key, value),
    )
    app = AppTest.from_function(_show_pixabay_settings).run()
    assert not app.exception
    field = app.text_input(key="pixabay_api_keys_input")
    assert field.value == "synthetic-stock-key"
    assert writes["pixabay_api_keys"] == ["synthetic-stock-key"]
    field.set_value("").run()
    assert not app.exception
    assert writes["pixabay_api_keys"] == []


def _show_video_provider_fields(provider, settings):
    from webui.settings.material_video import render_video_provider_settings

    render_video_provider_settings(provider, settings, tr=str)


def test_loomloom_reuses_the_active_shengsuan_key_without_creating_an_override(
    monkeypatch,
):
    from webui.settings import material_video

    settings = {"llm_provider": "shengsuanyun"}
    writes = []
    monkeypatch.setattr(
        material_video.config, "snapshot_config_with_pending", lambda section: settings
    )
    monkeypatch.setattr(
        material_video, "_set_runtime_config", lambda *args: writes.append(args)
    )
    app = AppTest.from_function(
        _show_video_provider_fields, args=("loomloom", settings)
    ).run()
    assert not app.exception
    assert [item.value for item in app.caption] == ["Shengsuan Cloud API Key Reused"]
    assert not app.text_input
    assert writes == []


def test_ofox_keeps_a_custom_vendor_and_a_placeholder_for_its_default_url(monkeypatch):
    from app.services import ofox
    from webui.settings import material_video

    writes = {}
    monkeypatch.setattr(
        material_video,
        "_set_runtime_config",
        lambda section, key, value: writes.__setitem__(key, value),
    )
    app = AppTest.from_function(
        _show_video_provider_fields,
        args=("ofox", {"ofox_provider": "synthetic-vendor"}),
    ).run()
    assert not app.exception
    assert app.selectbox[0].value == "synthetic-vendor"
    base_url = app.text_input(key="ofox_base_url_input")
    assert base_url.value == ""
    assert base_url.proto.placeholder == ofox.DEFAULT_BASE_URL
    assert writes["ofox_provider"] == "synthetic-vendor"
    assert writes["ofox_base_url"] == ofox.DEFAULT_BASE_URL
