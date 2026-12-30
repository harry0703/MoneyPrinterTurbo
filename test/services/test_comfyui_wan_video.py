"""Offline tests for the local Wan 2.2 (ComfyUI) video source."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from app.models.schema import VideoAspect
from app.services import comfyui_wan_video as wan

SETTINGS = {"comfyui_wan_base_url": "http://127.0.0.1:8188"}


def _response(json_body=None, content=b"", ok=True, status=200):
    return MagicMock(ok=ok, status_code=status, content=content, text="detail",
                     json=MagicMock(return_value=json_body))


def _server(history):
    def respond(method, url, **kwargs):
        if url.endswith("/prompt"):
            return _response({"prompt_id": "abc"})
        if url.endswith("/history/abc"):
            return _response({"abc": history})
        return _response(content=b"video-bytes")

    return respond


def test_generate_downloads_the_clip(tmp_path):
    history = {
        "status": {"status_str": "success"},
        "outputs": {"save": {"images": [{"filename": "a.mp4", "subfolder": "", "type": "output"}],
                             "animated": [True]}},
    }
    with patch.dict(wan.config.app, SETTINGS), patch.object(
        wan.requests, "request", side_effect=_server(history)
    ) as request:
        item = wan.generate_video("coffee", VideoAspect.portrait, str(tmp_path), seconds=3)

    assert open(item.url, "rb").read() == b"video-bytes"
    assert item.duration == 3
    workflow = request.call_args_list[0].kwargs["json"]["prompt"]
    assert workflow["latent"]["inputs"]["length"] == 73
    assert (workflow["latent"]["inputs"]["width"], workflow["latent"]["inputs"]["height"]) == (480, 832)


def test_generation_error_is_reported_with_the_prompt_id(tmp_path):
    history = {"status": {"status_str": "error", "messages": [
        ["execution_error", {"exception_message": "out of memory"}]]}}
    with patch.dict(wan.config.app, SETTINGS), patch.object(
        wan.requests, "request", side_effect=_server(history)
    ):
        with pytest.raises(wan.ComfyUIWanError, match="out of memory") as error:
            wan.generate_video("coffee", VideoAspect.landscape, str(tmp_path))
    assert error.value.task_id == "abc"
    assert not list(tmp_path.iterdir())


def test_unreachable_server_fails_the_preflight():
    with patch.dict(wan.config.app, SETTINGS), patch.object(
        wan.requests, "request", side_effect=requests.ConnectionError()
    ):
        with pytest.raises(wan.ComfyUIWanError, match="Is it running"):
            wan.check_server()


def test_disabled_until_an_address_is_set():
    assert not wan.is_enabled({})
    assert wan.is_enabled(SETTINGS)
