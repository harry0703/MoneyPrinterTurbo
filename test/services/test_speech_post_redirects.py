from unittest.mock import Mock

from loguru import logger
import requests

import pytest
from app.config import config
from app.providers.tts import elevenlabs, fish_audio, minimax, self_hosted, siliconflow, voxcpm


@pytest.mark.parametrize("status", [301, 302, 307, 308])
@pytest.mark.parametrize("provider", ["siliconflow", "minimax", "compatible", "fish", "voxcpm"])
def test_speech_redirect_is_terminal_and_preserves_existing_audio(monkeypatch, tmp_path, provider, status):
    response = Mock(status_code=status, text="redirect", content=b"not audio")
    response.headers = {"Location": "https://other-host.test/speech"}
    post = Mock(return_value=response)
    decode = Mock(side_effect=AssertionError("redirect response must not be decoded"))
    monkeypatch.setattr(requests, "post", post)
    for adapter in (siliconflow, minimax, self_hosted, fish_audio, voxcpm):
        monkeypatch.setattr(adapter, "AudioFileClip", decode)
    monkeypatch.setattr(config, "siliconflow", {"api_key": "test-key"})
    monkeypatch.setattr(config, "minimax_tts", {"api_key": "test-key"})
    monkeypatch.setattr(minimax, "get_minimax_tts_api_key", lambda: "test-key")
    monkeypatch.setattr(minimax, "get_minimax_tts_endpoint", lambda: "https://api.test/t2a")
    monkeypatch.setattr(fish_audio, "get_fish_audio_api_key", lambda: "test-key")
    monkeypatch.setattr(config, "voxcpm", {"api_key": "test-key", "model_id": "test-model"})
    monkeypatch.setattr(voxcpm.time, "sleep", lambda _: None)
    output = tmp_path / "previous.mp3"
    output.write_bytes(b"last successful narration")
    calls = {
        "siliconflow": lambda: siliconflow.siliconflow_tts("hello", "model", "voice", 1, str(output)),
        "minimax": lambda: minimax.minimax_tts("hello", "voice", 1, str(output)),
        "compatible": lambda: self_hosted._openai_compatible_tts("test", "https://api.test", "test-key", "model", "voice", "hello", 1, str(output)),
        "fish": lambda: fish_audio.fish_audio_tts("hello", str(output)),
        "voxcpm": lambda: voxcpm.voxcpm_tts("hello", "voice", str(output)),
    }
    assert calls[provider]() is None
    post.assert_called_once()
    assert post.call_args.kwargs["allow_redirects"] is False
    response.json.assert_not_called()
    decode.assert_not_called()
    assert output.read_bytes() == b"last successful narration"
    assert list(tmp_path.iterdir()) == [output]
    if provider == "voxcpm":
        response.close.assert_called_once()


@pytest.mark.parametrize("status", ["invalid_voice_settings", ["echoed-api-key"]])
def test_elevenlabs_error_response_cannot_echo_credentials_to_logs(monkeypatch, tmp_path, status):
    import json

    credential = "echoed-api-key"
    payload = json.dumps({"detail": {"status": status, "message": credential}}).encode()
    response = Mock(status_code=422)
    response.iter_content.return_value = [payload]
    post = Mock(return_value=response)
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(config, "elevenlabs", {"api_key": credential})
    messages = []
    handler = logger.add(lambda message: messages.append(message.record["message"]))
    try:
        assert elevenlabs.elevenlabs_tts("Hello", "voice", str(tmp_path / "voice.mp3")) is None
    finally:
        logger.remove(handler)

    post.assert_called_once()
    response.close.assert_called_once()
    assert any("422" in message for message in messages)
    assert all(credential not in message for message in messages)
