import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest

from app.config import config
from app.models.schema import VideoParams
from app.providers.tts import azure, gemini, self_hosted, siliconflow
from app.providers.tts.voices import parse_voice_name
from app.services import task, voice


@pytest.mark.parametrize("voice_id", ["Brand-Female-Narrator", "Brand-Male-Narrator", "BrandNarrator-Female", "BrandNarrator-V2"])
def test_custom_minimax_id_reaches_its_actual_http_adapter_unchanged(tmp_path, voice_id):
    if not shutil.which("ffmpeg"):
        pytest.skip("native FFmpeg required")
    encoded = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.2", "-f", "mp3", "-"], capture_output=True, check=True).stdout
    requests_seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            requests_seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({"base_resp": {"status_code": 0}, "data": {"status": 2, "audio": encoded.hex()}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        with patch.dict(config.minimax_tts, {"api_key": "fixture-key", "base_url": f"http://127.0.0.1:{server.server_port}/t2a_v2", "audio_format": "mp3"}), patch.object(task.utils, "task_dir", return_value=str(tmp_path)), patch.object(azure, "azure_tts_v2", side_effect=AssertionError("qualified provider routed to Azure")):
            audio_file, duration, maker = task.generate_audio("fixture", VideoParams(video_subject="Coffee", voice_name=f"minimax:{voice_id}"), "Coffee")
        assert audio_file and duration > 0 and maker is not None
        assert len(requests_seen) == 1
        assert requests_seen[0]["voice_setting"]["voice_id"] == voice_id
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", audio_file, "-f", "null", "-"], check=True)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        assert not thread.is_alive()


@pytest.mark.parametrize("label,expected", [
    ("zh-CN-XiaoyiNeural-Female", "zh-CN-XiaoyiNeural"),
    ("zh-CN-YunxiNeural-Male", "zh-CN-YunxiNeural"),
    ("zh-CN-XiaoxiaoMultilingualNeural-V2-Female", "zh-CN-XiaoxiaoMultilingualNeural-V2"),
])
def test_legacy_azure_labels_are_still_normalized(label, expected):
    assert parse_voice_name(label) == expected


def test_provider_label_handlers_still_remove_display_suffixes(tmp_path):
    cases = [
        ("siliconflow:FunAudioLLM/CosyVoice2-0.5B:alex-Male", siliconflow, "siliconflow_tts", 2, "FunAudioLLM/CosyVoice2-0.5B:alex"),
        ("kokoro:af_heart-Female", self_hosted, "kokoro_tts", 1, "af_heart"),
        ("chatterbox:default-Female", self_hosted, "chatterbox_tts", 1, "default"),
        ("gemini:Kore-Female", gemini, "gemini_tts", 1, "Kore"),
    ]
    for label, module, adapter, argument, expected in cases:
        with patch.object(module, adapter, return_value=object()) as provider:
            voice.tts("Coffee", parse_voice_name(label), 1, str(tmp_path / "audio.mp3"))
        assert provider.call_args.args[argument] == expected


@pytest.mark.parametrize("voice_name,provider_id", [
    ("none", "no-voice"),
    ("no-voice", "no-voice"),
    ("en-US-AriaNeural-Female", "azure-tts-v1"),
    ("en-US-AriaNeural-V2-Female", "azure-tts-v2"),
    ("siliconflow:Org/model:alex-Male", "siliconflow"),
    ("gemini:Kore-Firm", "gemini-tts"),
    ("mimo:冰糖-Female", "mimo-tts"),
    ("minimax:opaque:Male-V2", "minimax-tts"),
    ("elevenlabs:id:Name", "elevenlabs"),
    ("fish_audio:default:Default Voice", "fish_audio"),
    ("voxcpm:default", "voxcpm"),
    ("aniwaffle:voice_1:Narrator", "aniwaffle"),
    ("useapi-kling:voice_1:Narrator", "useapi-kling"),
    ("useapi-vids:Holt-Informative", "useapi-vids"),
    ("useapi-minimax:voice_1:Narrator (English)-Female", "useapi-minimax"),
    ("useapi-mureka:12345:Sarah (en)", "useapi-mureka"),
    ("chatterbox:default-Female", "chatterbox"),
    ("kokoro:af_heart", "kokoro"),
    ("removed-provider:voice", None),
])
def test_registered_provider_identity_is_shared_by_restore_and_dispatch(voice_name, provider_id):
    assert voice.infer_tts_provider(voice_name) == provider_id


def test_registered_provider_without_dispatch_does_not_fall_back_to_edge(tmp_path):
    with (
        patch.object(voice, "infer_tts_provider", return_value="new-provider"),
        patch.object(azure, "azure_tts_v1") as edge,
    ):
        assert voice.tts("Coffee", "new-provider:voice", 1.0, str(tmp_path / "audio.mp3")) is None
    edge.assert_not_called()


def test_unknown_qualified_voice_does_not_dispatch_or_pollute_edge_memory(tmp_path):
    from webui.features.audio.tts_providers import remember_tts_voice

    name = "removed-provider:opaque"
    provider = voice.infer_tts_provider(name)
    assert provider is None
    assert remember_tts_voice({}, provider, name) == {}
    with patch.dict(voice.SYNTHESIZERS, {"azure-tts-v1": lambda *args: pytest.fail("unexpected Edge call")}):
        assert voice.tts("Coffee", name, 1.0, str(tmp_path / "audio.mp3")) is None



# These examples exercise actual service dispatch, not just matching registry keys.
TTS_DISPATCH_EXAMPLES = {
    "azure-tts-v1": "en-US-AriaNeural-Female",
    "azure-tts-v2": "en-US-AriaNeural-V2-Female",
    "siliconflow": "siliconflow:Org/model:alex-Male",
    "gemini-tts": "gemini:Kore-Firm",
    "mimo-tts": "mimo:冰糖-Female",
    "minimax-tts": "minimax:opaque:Male-V2",
    "elevenlabs": "elevenlabs:id:Name",
    "fish_audio": "fish_audio:default:Default Voice",
    "voxcpm": "voxcpm:default",
    "aniwaffle": "aniwaffle:voice_1:Narrator",
    "useapi-kling": "useapi-kling:voice_1:Narrator-Female",
    "useapi-vids": "useapi-vids:Holt-Informative",
    "useapi-minimax": "useapi-minimax:voice_1:Narrator (English)-Female",
    "useapi-mureka": "useapi-mureka:12345:Sarah (en)",
    "chatterbox": "chatterbox:default-Female",
    "kokoro": "kokoro:af_heart",
}


def test_dispatch_examples_cover_all_tts_providers():
    from app.providers.tts.registry import TTS_PROVIDERS

    assert set(TTS_DISPATCH_EXAMPLES) == set(TTS_PROVIDERS)


@pytest.mark.parametrize("provider_id,voice_name", TTS_DISPATCH_EXAMPLES.items())
def test_tts_dispatch_preserves_identity_and_task_arguments(provider_id, voice_name, tmp_path):
    from unittest.mock import Mock

    output = str(tmp_path / "voice.mp3")
    result = object()
    handlers = {name: Mock(return_value=result) for name in voice.SYNTHESIZERS}
    kwargs = {
        "voxcpm_reference_audio": b"reference",
        "voxcpm_prompt_audio": b"prompt",
        "voxcpm_prompt_text": "reference text",
    }
    with patch.dict(voice.SYNTHESIZERS, handlers, clear=True):
        assert voice.tts("Coffee", voice_name, 1.15, output, 0.7, **kwargs) is result

    expected = kwargs if provider_id == "voxcpm" else {}
    handlers[provider_id].assert_called_once_with("Coffee", voice_name, 1.15, output, 0.7, **expected)
    assert sum(handler.call_count for handler in handlers.values()) == 1
