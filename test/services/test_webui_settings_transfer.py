import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.models.llm_provider import LLM_PROVIDER_REGISTRY, get_llm_provider
from app.models.schema import VideoParams
from webui.settings import transfer
from webui.settings.transfer import (
    KEY_BACKUP_SCHEMA,
    KEY_BACKUP_VERSION,
    MAX_SETTINGS_TRANSFER_BYTES,
    SETTINGS_PRESET_SCHEMA,
    SETTINGS_PRESET_VERSION,
    _apply_key_backup as apply_key_backup,
    _build_key_backup_payload as build_key_backup_payload,
    _build_settings_preset_payload as build_settings_preset_payload,
    _collect_key_backup as collect_key_backup,
    _count_backup_keys as count_backup_keys,
    _credential_widget_state_keys as credential_widget_state_keys,
    _is_credential_config_key as is_credential_config_key,
    _parse_key_backup as parse_key_backup,
    _parse_settings_preset as parse_settings_preset,
)


def _encode(payload):
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _sample_config_sections():
    return {
        "app": {
            "pexels_api_keys": ["pexels-1", " ", "pexels-2"],
            "openai_api_key": " sk-openai ",
            "coverr_api_keys": [],
            "gemini_api_key": "",
            "cloudflare_api_key": "cf-key",
            "cloudflare_account_id": "cf-account",
            "cloudflare_gateway_id": "cf-gateway",
            "video_language": "en-US",
            "upload_post_api_key": "api-key-123",
            "upload_post_username": "my-username",
            "volcengine_seedance_api_key": "ark-seedance-key",
            "ofox_api_key": "ofox-backup-key",
        },
        "azure": {"speech_key": "azure-key", "speech_region": "westeurope"},
        "elevenlabs": {"api_key": "eleven-key", "model_id": "eleven_v3"},
        "ui": {"language": "en", "font_size": 60},
    }


def test_settings_preset_payload_drops_local_file_parameters():
    params = VideoParams(video_subject="a cat").model_dump(mode="json")
    params["video_materials"] = [{"provider": "local", "url": "/tmp/clip.mp4"}]
    params["custom_audio_file"] = "/tmp/voice.mp3"
    params["bgm_file"] = "/tmp/song.mp3"

    payload = build_settings_preset_payload(params, "1.3.4")

    assert payload["schema"] == SETTINGS_PRESET_SCHEMA
    assert payload["version"] == SETTINGS_PRESET_VERSION
    assert payload["app_version"] == "1.3.4"
    assert "video_materials" not in payload["params"]
    assert "custom_audio_file" not in payload["params"]
    assert "bgm_file" not in payload["params"]
    assert payload["params"]["video_subject"] == "a cat"


def test_settings_preset_round_trip_preserves_generation_settings():
    params = VideoParams(
        video_subject="a cat",
        video_aspect="9:16",
        video_fit_mode="contain",
        image_motion="static",
        font_size=48,
        stroke_width=2.5,
        voice_volume=0.8,
        paragraph_number=3,
    ).model_dump(mode="json")

    restored = parse_settings_preset(
        _encode(build_settings_preset_payload(params, "1"))
    )

    assert restored["video_subject"] == "a cat"
    assert restored["video_aspect"] == "9:16"
    assert restored["video_fit_mode"] == "contain"
    assert restored["image_motion"] == "static"
    assert restored["font_size"] == 48
    assert restored["stroke_width"] == 2.5
    assert restored["voice_volume"] == 0.8
    assert restored["paragraph_number"] == 3


def test_settings_preset_round_trip_preserves_builtin_bgm_filename():
    params = VideoParams(
        video_subject="a cat",
        bgm_type="preset",
        bgm_file="output000.mp3",
    ).model_dump(mode="json")

    payload = build_settings_preset_payload(params, "1")
    restored = parse_settings_preset(_encode(payload))

    assert payload["params"]["bgm_file"] == "output000.mp3"
    assert restored["bgm_type"] == "preset"
    assert restored["bgm_file"] == "output000.mp3"


def test_settings_preset_rejects_unsafe_or_missing_builtin_bgm():
    for bgm_file in ("../output000.mp3", "missing-preset-song.mp3"):
        payload = {
            "schema": SETTINGS_PRESET_SCHEMA,
            "version": SETTINGS_PRESET_VERSION,
            "params": {
                "video_subject": "a cat",
                "bgm_type": "preset",
                "bgm_file": bgm_file,
            },
        }

        with pytest.raises(ValueError) as exc_info:
            parse_settings_preset(_encode(payload))
        assert "preset background music" in str(exc_info.value)


def test_settings_preset_accepts_file_without_video_subject():
    payload = {
        "schema": SETTINGS_PRESET_SCHEMA,
        "version": SETTINGS_PRESET_VERSION,
        "params": {"font_size": 72},
    }

    restored = parse_settings_preset(_encode(payload))

    assert restored["video_subject"] == ""
    assert restored["font_size"] == 72


def test_settings_preset_rejects_foreign_or_outdated_files():
    with pytest.raises(ValueError) as foreign_schema:
        parse_settings_preset(_encode({"schema": "something-else", "version": 1}))
    assert "unexpected schema" in str(foreign_schema.value)
    with pytest.raises(ValueError) as outdated_version:
        parse_settings_preset(
            _encode({"schema": SETTINGS_PRESET_SCHEMA, "version": 999})
        )
    assert "unsupported version" in str(outdated_version.value)
    with pytest.raises(ValueError) as missing_params:
        parse_settings_preset(
            _encode(
                {"schema": SETTINGS_PRESET_SCHEMA, "version": SETTINGS_PRESET_VERSION}
            )
        )
    assert "no params object" in str(missing_params.value)
    with pytest.raises(json.JSONDecodeError):
        parse_settings_preset(b"not json at all")


def test_settings_import_rejects_oversized_json_before_parsing():
    """An uploaded export must not turn a WebUI session into a huge JSON parse."""
    raw = _encode({
        "schema": SETTINGS_PRESET_SCHEMA,
        "version": SETTINGS_PRESET_VERSION,
        "params": {"font_size": 72},
        "padding": "x" * MAX_SETTINGS_TRANSFER_BYTES,
    })
    assert len(raw) > MAX_SETTINGS_TRANSFER_BYTES

    with pytest.raises(ValueError, match="exceeds.*2 MB"):
        parse_settings_preset(raw)


def test_settings_preset_rejects_invalid_parameter_values():
    payload = {
        "schema": SETTINGS_PRESET_SCHEMA,
        "version": SETTINGS_PRESET_VERSION,
        "params": {"video_subject": "a cat", "paragraph_number": 99},
    }

    with pytest.raises(Exception) as exc_info:
        parse_settings_preset(_encode(payload))
    assert "paragraph_number" in str(exc_info.value)


def test_key_backup_collects_credentials_and_their_companion_settings():
    backup = collect_key_backup(_sample_config_sections())

    assert backup == {
        "app": {
            "pexels_api_keys": ["pexels-1", "pexels-2"],
            "openai_api_key": "sk-openai",
            "cloudflare_api_key": "cf-key",
            "cloudflare_account_id": "cf-account",
            "cloudflare_gateway_id": "cf-gateway",
            "upload_post_api_key": "api-key-123",
            "upload_post_username": "my-username",
            "volcengine_seedance_api_key": "ark-seedance-key",
            "ofox_api_key": "ofox-backup-key",
        },
        "azure": {"speech_key": "azure-key", "speech_region": "westeurope"},
        "elevenlabs": {"api_key": "eleven-key"},
    }
    assert count_backup_keys(backup) == 12


def test_key_backup_carries_llm_provider_extra_fields_with_the_key():
    """
    Cloudflare AI Gateway 的 Key 单独恢复没有意义，必须带上网关标识。

    额外字段从 Provider Registry 读取，因此以后新增的 Provider 字段也会
    自动进入备份。
    """
    cloudflare = get_llm_provider("cloudflare")
    extra_config_keys = [
        cloudflare.config_key(field.config_suffix) for field in cloudflare.extra_fields
    ]
    assert extra_config_keys == ["cloudflare_account_id", "cloudflare_gateway_id"]

    sections = _sample_config_sections()
    restored = parse_key_backup(
        _encode(build_key_backup_payload(sections, "1.3.4")), sections
    )

    assert restored["app"]["cloudflare_api_key"] == "cf-key"
    assert restored["app"]["cloudflare_account_id"] == "cf-account"
    assert restored["app"]["cloudflare_gateway_id"] == "cf-gateway"


def test_key_backup_companion_keys_stay_in_sync_with_the_provider_registry():
    companion_app_keys = set(transfer.CREDENTIAL_COMPANION_KEYS["app"])
    registry_extra_keys = {
        provider.config_key(field.config_suffix)
        for provider in LLM_PROVIDER_REGISTRY
        for field in provider.extra_fields
    }

    assert companion_app_keys == registry_extra_keys
    assert registry_extra_keys


def test_key_backup_skips_interface_preferences_section():
    backup = collect_key_backup({"ui": {"language": "en", "openai_api_key": "leak"}})

    assert backup == {}


def test_key_backup_round_trip_restores_every_saved_key():
    sections = _sample_config_sections()
    payload = build_key_backup_payload(sections, "1.3.4")

    restored = parse_key_backup(_encode(payload), sections)

    assert restored == collect_key_backup(sections)
    # Explicit assertion for upload_post credentials restoration requested by reviewer
    assert restored["app"]["upload_post_api_key"] == "api-key-123"
    assert restored["app"]["upload_post_username"] == "my-username"
    assert restored["app"]["volcengine_seedance_api_key"] == "ark-seedance-key"
    assert restored["app"]["ofox_api_key"] == "ofox-backup-key"


def test_key_backup_import_ignores_unknown_sections_and_non_key_settings():
    payload = {
        "schema": KEY_BACKUP_SCHEMA,
        "version": KEY_BACKUP_VERSION,
        "keys": {
            "app": {"openai_api_key": "sk-openai", "ffmpeg_path": "/usr/bin/ffmpeg"},
            "ui": {"openai_api_key": "leak"},
            "unknown_section": {"openai_api_key": "sk-other"},
        },
    }

    restored = parse_key_backup(_encode(payload), _sample_config_sections())

    assert restored == {"app": {"openai_api_key": "sk-openai"}}


def test_key_backup_import_rejects_files_without_any_key():
    payload = {
        "schema": KEY_BACKUP_SCHEMA,
        "version": KEY_BACKUP_VERSION,
        "keys": {"app": {"openai_api_key": ""}},
    }

    with pytest.raises(ValueError) as exc_info:
        parse_key_backup(_encode(payload), _sample_config_sections())
    assert "no restorable keys" in str(exc_info.value)


def test_key_backup_import_tolerates_utf8_bom_written_by_windows_editors():
    sections = _sample_config_sections()
    payload = build_key_backup_payload(sections, "1.3.4")
    raw = "﻿" + json.dumps(payload, ensure_ascii=False)

    restored = parse_key_backup(raw.encode("utf-8"), sections)

    assert restored["azure"]["speech_key"] == "azure-key"


def test_credential_widget_state_keys_match_settings_inputs():
    assert credential_widget_state_keys("app", "pexels_api_keys") == (
        "pexels_api_keys_input",
    )
    assert credential_widget_state_keys("app", "openai_api_key") == (
        "openai_api_key_input",
    )
    assert credential_widget_state_keys("app", "volcengine_seedance_api_key") == (
        "volcengine_seedance_api_key_input",
    )
    assert credential_widget_state_keys("app", "ofox_api_key") == (
        "ofox_api_key_input",
    )
    assert credential_widget_state_keys("azure", "speech_key") == (
        "azure_speech_key_input",
    )
    assert credential_widget_state_keys("minimax_tts", "api_key") == (
        "minimax_tts_api_key_input",
    )


def test_credential_widget_state_keys_cover_shared_input_aliases():
    """音频面板为同一份密钥提供了第二个输入框，别名必须一起返回。"""
    assert credential_widget_state_keys("app", "gemini_api_key") == (
        "gemini_api_key_input",
        "gemini_tts_api_key_input",
    )
    assert credential_widget_state_keys("app", "mimo_api_key") == (
        "mimo_api_key_input",
        "mimo_tts_api_key_input",
    )
    assert credential_widget_state_keys("app", "loomloom_api_token") == (
        "loomloom_api_token_input",
    )


def test_apply_key_backup_writes_config_and_clears_every_widget_alias(monkeypatch):
    updates = []
    fake_st = SimpleNamespace(session_state={})
    monkeypatch.setattr(transfer, "st", fake_st)
    monkeypatch.setattr(
        transfer, "_set_runtime_config",
        lambda section, key, value: updates.append((section, key, value)),
    )
    fake_st.session_state.update(
        {
            "gemini_api_key_input": "stale-gemini",
            "gemini_tts_api_key_input": "stale-gemini",
            "loomloom_api_token_input": "stale-loomloom",
            "azure_speech_key_input": "stale-azure",
            "elevenlabs_voices_stale-key": ["old voice"],
            "video_subject": "untouched",
        }
    )

    restored_count = apply_key_backup(
        {
            "app": {
                "gemini_api_key": "new-gemini",
                "loomloom_api_token": "new-loomloom",
            },
            "azure": {"speech_key": "new-azure", "speech_region": "westeurope"},
        }
    )

    assert restored_count == 4
    assert sorted(updates) == [
        ("app", "gemini_api_key", "new-gemini"),
        ("app", "loomloom_api_token", "new-loomloom"),
        ("azure", "speech_key", "new-azure"),
        ("azure", "speech_region", "westeurope"),
    ]
    # 每一个别名控件状态都必须消失，否则旧密钥会在下一次 rerun 写回配置。
    assert fake_st.session_state == {"video_subject": "untouched"}


def test_credential_config_key_detection_covers_project_naming():
    assert is_credential_config_key("openai_api_key")
    assert is_credential_config_key("pexels_api_keys")
    assert is_credential_config_key("loomloom_api_token")
    assert is_credential_config_key("speech_key")
    assert not is_credential_config_key("openai_base_url")
    assert not is_credential_config_key("ffmpeg_path")

@pytest.mark.parametrize("raw", [b"\xff", b'{"bad-json"', b"[]"])
def test_invalid_preset_does_not_replace_draft_or_retry_the_same_upload(monkeypatch, raw):
    state = {"settings_preset_payload": {"video_subject": "existing draft"}}
    ui = Mock(session_state=state)
    ui.expander.return_value = nullcontext()
    ui.file_uploader.return_value = SimpleNamespace(file_id="invalid", getvalue=Mock(return_value=raw))
    monkeypatch.setattr(transfer, "st", ui)
    params = VideoParams(video_subject="new draft")

    transfer._render_settings_transfer(params, tr=lambda key: key)
    transfer._render_settings_transfer(params, tr=lambda key: key)

    assert state == {
        "settings_preset_payload": {"video_subject": "existing draft"},
        "settings_preset_file_id": "invalid",
    }
    ui.file_uploader.return_value.getvalue.assert_called_once()
    ui.error.assert_called_once_with("Settings Preset Import Failed")
    ui.rerun.assert_not_called()


@pytest.mark.parametrize("valid", [False, True])
def test_backup_upload_saves_only_valid_credentials_once(monkeypatch, valid):
    state = {}
    ui = Mock(session_state=state)
    raw = _encode({
        "schema": KEY_BACKUP_SCHEMA, "version": KEY_BACKUP_VERSION,
        "keys": {"app": {"openai_api_key": "test-credential" if valid else {"invalid": True},
                         "video_language": "not-a-credential"}},
    })
    ui.file_uploader.return_value = SimpleNamespace(file_id="one-upload", getvalue=Mock(return_value=raw))
    apply = Mock(return_value=1)
    save = Mock()
    monkeypatch.setattr(transfer, "st", ui)
    monkeypatch.setattr(transfer, "runtime_config_sections", _sample_config_sections)
    monkeypatch.setattr(transfer, "_apply_key_backup", apply)
    monkeypatch.setattr(transfer, "_save_runtime_config", save)
    def translate(key):
        return key if key != "Keys Restored" else "Keys Restored: {count}"

    transfer._render_key_backup_settings(nullcontext(), tr=translate)
    assert state["key_backup_file_id"] == "one-upload"
    assert state["key_backup_message"][0] == ("success" if valid else "error")
    transfer._render_key_backup_settings(nullcontext(), tr=translate)

    ui.file_uploader.return_value.getvalue.assert_called_once()
    ui.rerun.assert_called_once_with(scope="app")
    if valid:
        apply.assert_called_once_with({"app": {"openai_api_key": "test-credential"}})
        save.assert_called_once()
    else:
        apply.assert_not_called()
        save.assert_not_called()
        ui.error.assert_called_once_with("Key Restore Failed")
