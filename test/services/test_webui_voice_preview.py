import hashlib
import shutil
import unicodedata
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from streamlit.testing.v1 import AppTest

from app.config import config
from app.models.schema import VideoParams
from app.services import task as tm
from app.services import voice
from app.services import webui_task
from app.utils import utils
from webui.features.audio import preview, voxcpm_panel
from webui.features.audio.duration import estimate_voiceover_duration_range


ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"


def _bind_voxcpm_state(monkeypatch, state):
    streamlit = SimpleNamespace(session_state=state, spinner=lambda _: nullcontext())
    monkeypatch.setattr(voxcpm_panel, "st", streamlit)
    monkeypatch.setattr(preview, "st", streamlit)
    monkeypatch.setattr(
        voxcpm_panel.voxcpm, "prepare_voxcpm_reference_audio", lambda audio, _: audio
    )
    monkeypatch.setattr(voxcpm_panel.voxcpm, "VOXCPM_REFERENCE_AUDIO_MAX_UPLOAD_BYTES", 1024)


class _FakeAudioUpload:
    def __init__(self, name: str, payload: bytes):
        self.name = name
        self.size = len(payload)
        self._payload = payload

    def getvalue(self):
        return self._payload


def _session_audio(payload: bytes) -> dict:
    return {
        "audio_bytes": payload,
        "audio_digest": hashlib.sha256(payload).hexdigest(),
        "upload_digest": hashlib.sha256(payload).hexdigest(),
    }


def _button_by_key(app, key):
    return next(
        button
        for button in app.button
        if str(getattr(button, "key", "")).startswith(key)
    )


def test_duration_estimator_is_local_and_respects_voice_rate():
    """本地估算应覆盖中英文，并随用户选择的语速合理缩短。"""
    estimate = estimate_voiceover_duration_range
    # Hindi, Tamil and Arabic vowel signs are part of the word they stand in.
    words = estimate("one two three four five six seven", 1.0)
    assert estimate("हिन्दी में यह एक छोटा वाक्य है", 1.0) == words
    assert estimate("இது ஒரு சிறிய வாக்கியம் இது ஒரு சிறிய", 1.0) == words
    assert estimate("مَرْحَبًا one two three four five six", 1.0) == words
    script = "人工智能正在改变日常生活。它可以帮助我们整理信息，也能提高效率。"

    normal_range = estimate(script, 1.0)
    fast_range = estimate(script, 2.0)

    assert normal_range is not None
    assert fast_range is not None
    assert normal_range[0] < normal_range[1]
    assert fast_range[0] < normal_range[0]
    assert estimate("", 1.0) is None
    assert estimate("AI tools can simplify repetitive work.", 1.0) is not None


def test_duration_estimator_counts_decomposed_hangul_as_syllables():
    script = "오늘은 날씨가 좋아서 공원에서 산책을 했습니다."
    estimate = estimate_voiceover_duration_range
    assert estimate(unicodedata.normalize("NFD", script), 1.0) == estimate(script, 1.0)


def test_duration_estimator_adds_edge_pause_tags_at_full_length():
    """停顿标签只在 Edge TTS 下生效，时长固定，标签文字本身不计入估算。"""
    estimate = estimate_voiceover_duration_range
    plain = "First tip. Second tip."
    paused = "First tip. [pause: 10s] Second tip."
    low, high = estimate(plain, 2.0)

    assert estimate(paused, 2.0, "en-US-JennyNeural-Female") == (
        round(low + 10, 1),
        round(high + 10, 1),
    )
    assert estimate(paused, 2.0, "gemini:Zephyr-Bright") == (low, high)


def test_provider_signature_changes_when_api_key_changes(monkeypatch):
    """只修改 API Key 也必须让试听缓存失效，不能伪装成新凭证验证成功。"""
    test_config = SimpleNamespace(
        app={"gemini_api_key": "old-gemini", "mimo_api_key": "old-mimo"},
        azure={"speech_region": "eastasia", "speech_key": "old-azure"},
        siliconflow={"api_key": "old-siliconflow"},
        elevenlabs={"api_key": "old-elevenlabs", "model_id": "eleven_v3"},
        chatterbox={
            "api_key": "old-chatterbox",
            "base_url": "http://127.0.0.1:4123/v1",
            "model_id": "chatterbox",
        },
        voxcpm={
            "api_key": "old-voxcpm",
            "base_url": "https://api.modelbest.cn/v1",
            "model_id": "speech-model",
            "voice_id": "default",
        },
    )
    monkeypatch.setattr(preview, "config", test_config)
    provider_signature = preview.get_voice_preview_provider_signature

    old_signature = provider_signature("elevenlabs")
    test_config.elevenlabs["api_key"] = "new-elevenlabs"
    new_signature = provider_signature("elevenlabs")

    assert old_signature != new_signature
    assert "old-elevenlabs" not in str(old_signature)
    assert "new-elevenlabs" not in str(new_signature)


@pytest.mark.parametrize(
    ("provider", "section", "field", "new_value"),
    [
        ("fish_audio", "fish_audio", "model", "s2-pro"),
        ("fish_audio", "fish_audio", "api_key", "new-fish-test-token"),
        ("fish_audio", None, "FISH_API_KEY", "new-fish-env-test-token"),
        ("mimo-tts", "app", "mimo_api_key", "new-mimo-test-token"),
        ("mimo-tts", "app", "mimo_base_url", "https://second.example.test/v1"),
        ("mimo-tts", "app", "mimo_tts_model_name", "second-model"),
        ("mimo-tts", "app", "mimo_tts_style_prompt", "a different test style"),
    ],
)
def test_changed_fish_and_mimo_settings_invalidate_cached_full_preview(
    provider, section, field, new_value, monkeypatch
):
    monkeypatch.setattr(config, "ui", {"tts_server": provider})
    monkeypatch.setattr(config, "fish_audio", {"api_key": "", "model": "s3-pro"})
    monkeypatch.setattr(config, "app", {"mimo_api_key": "old-mimo-test-token"})
    monkeypatch.setenv("FISH_API_KEY", "old-fish-test-token")
    if provider == "fish_audio" and section is not None:
        config.fish_audio["api_key"] = "configured-fish-test-token"

    voice_name = "fish_audio:default:Default Voice" if provider == "fish_audio" else "mimo:Mia-Female"
    params = VideoParams(video_subject="Test", video_script="Test narration", voice_name=voice_name)
    signature = preview.get_voice_preview_provider_signature(provider)
    fingerprint = preview.voice_preview_fingerprint(
        preview_type="full", content=params.video_script, tts_server=provider,
        voice_name=voice_name, voice_rate=params.voice_rate, voice_volume=params.voice_volume,
        provider_signature=signature,
    )
    monkeypatch.setattr(preview, "st", SimpleNamespace(session_state={
        "voice_preview_audio": {
            "fingerprint": fingerprint, "preview_type": "full", "audio_bytes": b"test audio",
            "duration": 1.0, "sub_maker": object(),
        }
    }))
    assert preview.get_reusable_full_voice_preview(params, "tts") is not None

    if section is None:
        monkeypatch.setenv(field, new_value)
    else:
        monkeypatch.setitem(getattr(config, section), field, new_value)
    updated_signature = preview.get_voice_preview_provider_signature(provider)
    assert updated_signature != signature
    assert "test-token" not in repr(updated_signature)
    assert preview.get_reusable_full_voice_preview(params, "tts") is None


def test_voxcpm_preview_signature_tracks_endpoint_model_and_credentials(monkeypatch):
    session_state = {}
    test_config = SimpleNamespace(
        app={}, azure={}, siliconflow={}, elevenlabs={}, chatterbox={}, kokoro={},
        voxcpm={
            "api_key": "old-key",
            "base_url": "https://api.modelbest.cn/v1",
            "model_id": "speech-model-a",
            "voice_id": "default",
        },
    )
    _bind_voxcpm_state(monkeypatch, session_state)
    monkeypatch.setattr(preview, "config", test_config)
    provider_signature = preview.get_voice_preview_provider_signature

    original = provider_signature("voxcpm")
    test_config.voxcpm["model_id"] = "speech-model-b"
    changed_model = provider_signature("voxcpm")
    test_config.voxcpm["api_key"] = "new-key"
    changed_key = provider_signature("voxcpm")
    session_state["voxcpm_reference_audio"] = {"audio_digest": "new-reference"}
    changed_reference = provider_signature("voxcpm")
    session_state["voxcpm_high_fidelity_enabled"] = True
    session_state["voxcpm_prompt_text_input"] = "delivery transcript"
    reused_reference_as_prompt = provider_signature("voxcpm")
    session_state["voxcpm_separate_prompt_audio_enabled"] = True
    session_state["voxcpm_prompt_audio"] = {"audio_digest": "new-prompt"}
    changed_prompt = provider_signature("voxcpm")

    assert original != changed_model != changed_key != changed_reference
    assert changed_reference != reused_reference_as_prompt != changed_prompt
    assert "old-key" not in str(original)
    assert "new-key" not in str(changed_key)


def test_replacing_shared_reference_clears_its_transcript(monkeypatch):
    session_state = {
        "voxcpm_reference_audio": _session_audio(b"clip-a"),
        "voxcpm_high_fidelity_enabled": True,
        "voxcpm_separate_prompt_audio_enabled": False,
        "voxcpm_prompt_text_input": "clip A transcript",
    }
    _bind_voxcpm_state(monkeypatch, session_state)

    voxcpm_panel.sync_voxcpm_reference_audio(
        _FakeAudioUpload("clip-b.wav", b"clip-b"), tr=lambda key: key
    )

    assert "voxcpm_prompt_text_input" not in session_state


def test_replacing_separate_delivery_audio_clears_transcript_but_not_identity_change(monkeypatch):
    session_state = {
        "voxcpm_reference_audio": _session_audio(b"identity-a"),
        "voxcpm_prompt_audio": _session_audio(b"delivery-a"),
        "voxcpm_high_fidelity_enabled": True,
        "voxcpm_separate_prompt_audio_enabled": True,
        "voxcpm_prompt_text_input": "delivery A transcript",
    }
    _bind_voxcpm_state(monkeypatch, session_state)

    voxcpm_panel.sync_voxcpm_reference_audio(
        _FakeAudioUpload("identity-b.wav", b"identity-b"), tr=lambda key: key
    )
    assert session_state["voxcpm_prompt_text_input"] == "delivery A transcript"

    voxcpm_panel.sync_voxcpm_prompt_audio(
        _FakeAudioUpload("delivery-b.wav", b"delivery-b"), tr=lambda key: key
    )
    assert "voxcpm_prompt_text_input" not in session_state


def test_switching_prompt_example_modes_clears_transcript(monkeypatch):
    session_state = {
        "voxcpm_prompt_example_mode": False,
        "voxcpm_prompt_text_input": "shared transcript",
    }
    _bind_voxcpm_state(monkeypatch, session_state)

    voxcpm_panel.sync_voxcpm_prompt_example_mode(True)

    assert "voxcpm_prompt_text_input" not in session_state


def test_invalid_reference_upload_blocks_voxcpm_preview_only(monkeypatch):
    session_state = {"voxcpm_reference_audio_error": "invalid WAV"}
    _bind_voxcpm_state(monkeypatch, session_state)

    assert (
        voxcpm_panel.get_voxcpm_preview_validation_error(
            "voxcpm", "voxcpm:default", tr=lambda key: key
        )
        == "invalid WAV"
    )
    assert (
        voxcpm_panel.get_voxcpm_preview_validation_error(
            "azure-tts-v1", "zh-CN-XiaoxiaoNeural-Female", tr=lambda key: key
        )
        == ""
    )


@pytest.mark.parametrize("outcome", ["success", "empty", "raises", "busy"])
def test_preview_does_not_keep_temporary_audio(tmp_path, monkeypatch, outcome):
    published = []
    monkeypatch.setattr(preview.utils, "storage_dir", lambda *_, **__: str(tmp_path))
    monkeypatch.setattr(
        preview.config, "try_runtime_config_lock", lambda: nullcontext(outcome != "busy")
    )
    monkeypatch.setattr(preview.voice, "get_audio_duration", lambda _: 1.25)

    def generate(**kwargs):
        target = Path(kwargs["voice_file"])
        published.append(target)
        target.write_bytes(b"" if outcome == "empty" else b"RIFF0123WAVE")
        if outcome == "raises":
            raise ValueError("test synth failure")
        return object()

    monkeypatch.setattr(preview.voice, "tts", generate)
    arguments = dict(content="Synthetic", preview_type="test", selected_tts_server="kokoro",
                     voice_name="kokoro:af_heart", voice_rate=1.0, voice_volume=1.0)
    if outcome == "raises":
        with pytest.raises(ValueError, match="test synth failure"):
            preview.synthesize_voice_preview(**arguments)
    else:
        result = preview.synthesize_voice_preview(**arguments)
        if outcome == "busy":
            assert result == {"busy": True}
        elif outcome == "empty":
            assert result is None
        else:
            assert result["mime_type"] == "audio/wav"
            assert result["duration"] == 1.25
    assert len(published) == (0 if outcome == "busy" else 1)
    assert list(tmp_path.iterdir()) == []


def test_full_voiceover_preview_is_disabled_until_script_exists():
    """完整预览必须由用户主动触发，文案为空时不能误调用商业 TTS。"""
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="azure-tts-v1",
        voice_name="zh-CN-XiaoxiaoNeural-Female",
    )
    with (
        patch.object(config, "ui", test_ui),
        patch.object(config, "save_config"),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "zh"
        app.run()

    full_preview = _button_by_key(
        app,
        "generate_full_voiceover_preview_button",
    )
    assert full_preview.disabled
    assert any("填写视频文案后" in item.value for item in app.caption)


def test_script_shows_estimate_and_enables_full_voiceover_preview():
    """填写文案后展示免费估算，并明确完整预览可能产生 API 成本。"""
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="azure-tts-v1",
        voice_name="zh-CN-XiaoxiaoNeural-Female",
    )
    with (
        patch.object(config, "ui", test_ui),
        patch.object(config, "save_config"),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "zh"
        app.session_state["video_script"] = (
            "人工智能正在改变日常生活。合理使用工具，可以帮助我们提高工作效率。"
        )
        app.run()

    full_preview = _button_by_key(
        app,
        "generate_full_voiceover_preview_button",
    )
    assert not full_preview.disabled
    assert any("本地估算，不调用 API" in item.value for item in app.caption)
    assert "可能消耗 API 额度" in full_preview.help
    assert [str(item.value) for item in app.exception] == []


def test_short_preview_autoplays_only_after_explicit_click_and_reuses_cache():
    """短试听应立即播放；普通 rerun 不重播，重复点击也不重复调用 TTS。"""
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="azure-tts-v1",
        voice_name="zh-CN-XiaoxiaoNeural-Female",
    )

    def fake_tts(**kwargs):
        Path(kwargs["voice_file"]).write_bytes(
            b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32
        )
        return object()

    with (
        patch.object(config, "ui", test_ui),
        patch.object(config, "save_config"),
        patch.object(voice, "tts", side_effect=fake_tts) as synthesize,
        patch.object(voice, "get_audio_duration", return_value=3.0),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "zh"
        app.run()

        _button_by_key(app, "play_voice_button").click().run()
        assert len(app.get("audio")) == 1
        assert app.get("audio")[0].proto.autoplay

        app.run()
        assert len(app.get("audio")) == 1
        assert not app.get("audio")[0].proto.autoplay

        _button_by_key(app, "play_voice_button").click().run()

    synthesize.assert_called_once()
    assert app.get("audio")[0].proto.autoplay
    assert [str(item.value) for item in app.exception] == []


def test_full_preview_uses_script_and_reuses_identical_cached_audio():
    """完整试听使用当前文案，相同参数重复点击时不得再次调用 TTS。"""
    script = "这是一段用于验证完整配音预览缓存的测试文案。"
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="azure-tts-v1",
        voice_name="zh-CN-XiaoxiaoNeural-Female",
    )

    def fake_tts(**kwargs):
        # 文件扩展名虽然是 mp3，但真实 TTS 可能返回 WAV；这个最小文件头同时
        # 验证 WebUI 会按内容识别播放器 MIME，而不是盲信扩展名。
        Path(kwargs["voice_file"]).write_bytes(
            b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32
        )
        return object()

    with (
        patch.object(config, "ui", test_ui),
        patch.object(config, "save_config"),
        patch.object(voice, "tts", side_effect=fake_tts) as synthesize,
        patch.object(voice, "get_audio_duration", return_value=12.3),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "zh"
        app.session_state["video_script"] = script
        app.run()

        _button_by_key(
            app,
            "generate_full_voiceover_preview_button",
        ).click().run()
        _button_by_key(
            app,
            "generate_full_voiceover_preview_button",
        ).click().run()

    synthesize.assert_called_once()
    assert synthesize.call_args.kwargs["text"] == script
    assert len(app.get("audio")) == 1
    assert not app.get("audio")[0].proto.autoplay
    assert any("实际配音时长：12.3 秒" in item.value for item in app.caption)
    assert [str(item.value) for item in app.exception] == []


def test_full_preview_reports_when_tts_returns_no_audio():
    """TTS 返回空结果时必须给出可操作提示，不能让按钮点击后无任何反馈。"""
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="azure-tts-v1",
        voice_name="zh-CN-XiaoxiaoNeural-Female",
    )
    with (
        patch.object(config, "ui", test_ui),
        patch.object(config, "save_config"),
        patch.object(voice, "tts", return_value=None),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "zh"
        app.session_state["video_script"] = "验证配音服务空响应。"
        app.run()
        _button_by_key(
            app,
            "generate_full_voiceover_preview_button",
        ).click().run()

    assert [item.value for item in app.error] == [
        "配音服务未返回试听音频，请检查相关设置和应用日志。"
    ]
    assert [str(item.value) for item in app.exception] == []


def test_full_preview_returns_immediately_when_runtime_config_is_busy():
    """后台任务持有配置锁时，试听应提示稍后重试而不是阻塞页面。"""
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="azure-tts-v1",
        voice_name="zh-CN-XiaoxiaoNeural-Female",
    )
    with (
        patch.object(config, "ui", test_ui),
        patch.object(config, "save_config"),
        patch.object(
            config,
            "try_runtime_config_lock",
            return_value=nullcontext(False),
        ),
        patch.object(voice, "tts") as synthesize,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "zh"
        app.session_state["video_script"] = "验证忙碌状态不会阻塞页面。"
        app.run()
        _button_by_key(
            app,
            "generate_full_voiceover_preview_button",
        ).click().run()

    synthesize.assert_not_called()
    warning_messages = [item.value for item in app.warning]
    assert "当前有视频任务正在使用配音配置，请稍后重试。" in warning_messages


def test_full_preview_warns_when_audio_duration_is_unavailable():
    """音频可播放但无法解码时长时，不能把 0.0 秒展示为真实结果。"""
    test_ui = dict(
        config.ui,
        voice_mode="tts",
        tts_server="azure-tts-v1",
        voice_name="zh-CN-XiaoxiaoNeural-Female",
    )

    def fake_tts(**kwargs):
        Path(kwargs["voice_file"]).write_bytes(
            b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32
        )
        return object()

    with (
        patch.object(config, "ui", test_ui),
        patch.object(config, "save_config"),
        patch.object(voice, "tts", side_effect=fake_tts),
        patch.object(voice, "get_audio_duration", return_value=0),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "zh"
        app.session_state["video_script"] = "验证无法读取试听音频时长的提示。"
        app.run()
        _button_by_key(
            app,
            "generate_full_voiceover_preview_button",
        ).click().run()

    assert len(app.get("audio")) == 1
    warning_messages = [item.value for item in app.warning]
    assert "试听音频已生成，但无法读取准确时长，请检查应用日志。" in warning_messages


def test_task_reuses_matching_full_preview_without_calling_tts():
    """参数完全一致时，正式任务应复用试听音频和字幕时间轴。"""
    task_id = "reuse-full-voice-preview"
    task_dir = Path(utils.task_dir(task_id))
    audio_file = task_dir / "audio.mp3"
    audio_file.write_bytes(b"preview audio")
    sub_maker = object()
    script = "完整试听和正式任务使用同一段文案。"
    params = VideoParams(
        video_subject="preview reuse",
        video_script=script,
        voice_name="zh-CN-XiaoxiaoNeural-Female",
        voice_rate=1.2,
        voice_volume=1.0,
    )
    preview = {
        "audio_file": str(audio_file),
        "duration": 8.2,
        "sub_maker": sub_maker,
        "script": script,
        "voice_name": params.voice_name,
        "voice_rate": params.voice_rate,
        "voice_volume": params.voice_volume,
    }

    try:
        with patch.object(tm.voice, "tts") as synthesize:
            result = tm.generate_audio(
                task_id,
                params,
                script,
                voice_preview=preview,
            )
    finally:
        shutil.rmtree(task_dir, ignore_errors=True)

    assert result == (str(audio_file.resolve()), 9, sub_maker)
    synthesize.assert_not_called()


def test_task_regenerates_audio_when_preview_parameters_changed():
    """文案或配音参数变化后必须回退 TTS，不能复用已经过期的完整试听。"""
    task_id = "stale-full-voice-preview"
    task_dir = Path(utils.task_dir(task_id))
    audio_file = task_dir / "audio.mp3"
    audio_file.write_bytes(b"stale preview audio")
    script = "正式任务需要使用新的语速重新生成配音。"
    params = VideoParams(
        video_subject="stale preview",
        video_script=script,
        voice_name="zh-CN-XiaoxiaoNeural-Female",
        voice_rate=1.5,
        voice_volume=1.0,
    )
    preview = {
        "audio_file": str(audio_file),
        "duration": 8.2,
        "sub_maker": object(),
        "script": script,
        "voice_name": params.voice_name,
        "voice_rate": 1.0,
        "voice_volume": params.voice_volume,
    }
    regenerated_sub_maker = object()

    try:
        with (
            patch.object(
                tm.voice,
                "tts",
                return_value=regenerated_sub_maker,
            ) as synthesize,
            patch.object(tm.voice, "get_audio_duration", return_value=6),
        ):
            result = tm.generate_audio(
                task_id,
                params,
                script,
                voice_preview=preview,
            )
    finally:
        shutil.rmtree(task_dir, ignore_errors=True)

    assert result[1:] == (6, regenerated_sub_maker)
    synthesize.assert_called_once()
    assert synthesize.call_args.kwargs["voice_rate"] == 1.5


def test_non_default_volume_regenerates_audio_without_double_gain():
    """非默认音量必须回退原流程，避免 TTS 与视频合成阶段重复应用增益。"""
    task_id = "voice-volume-forwarding"
    task_dir = Path(utils.task_dir(task_id))
    audio_file = task_dir / "audio.mp3"
    audio_file.write_bytes(b"preview with provider-side volume")
    script = "非默认音量需要按原流程生成配音。"
    params = VideoParams(
        video_subject="voice volume",
        video_script=script,
        voice_name="zh-CN-XiaoxiaoNeural-Female",
        voice_rate=1.2,
        voice_volume=1.5,
    )
    sub_maker = object()
    preview = {
        "audio_file": str(audio_file),
        "duration": 5.0,
        "sub_maker": object(),
        "script": script,
        "voice_name": params.voice_name,
        "voice_rate": params.voice_rate,
        "voice_volume": params.voice_volume,
    }

    try:
        with (
            patch.object(tm.voice, "tts", return_value=sub_maker) as synthesize,
            patch.object(tm.voice, "get_audio_duration", return_value=5),
        ):
            result = tm.generate_audio(
                task_id,
                params,
                script,
                voice_preview=preview,
            )
    finally:
        shutil.rmtree(task_dir, ignore_errors=True)

    assert result[1:] == (5, sub_maker)
    synthesize.assert_called_once()
    assert "voice_volume" not in synthesize.call_args.kwargs


def test_webui_worker_forwards_voice_preview_to_pipeline():
    """后台任务包装层不能丢失提交时已经校验过的试听缓存。"""
    preview = {"audio_file": "audio.mp3", "duration": 5.0}
    with (
        patch.object(webui_task.tm, "start", return_value={"videos": []}) as start,
        patch.object(
            webui_task.config,
            "runtime_config_lock",
            return_value=nullcontext(),
        ),
    ):
        webui_task._run_generation(
            "preview-forwarding",
            VideoParams(video_subject="preview forwarding"),
            capture_logs=False,
            voice_preview=preview,
        )

    assert start.call_args.kwargs["voice_preview"] == preview
