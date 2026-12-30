"""Offline tests for the Fooocus image source."""

import io
from unittest.mock import MagicMock, patch

import pytest
import requests
from PIL import Image

from app.models.schema import VideoAspect
from app.services import comfyui_fooocus_image as fooocus

SETTINGS = {"comfyui_wan_base_url": "http://127.0.0.1:8188"}


def test_generate_saves_the_image(tmp_path):
    png = io.BytesIO()
    Image.new("RGB", (768, 1344)).save(png, "PNG")
    history = {"abc": {"status": {"status_str": "success"}, "outputs": {"save": {"images": [
        {"filename": "a.png", "subfolder": "", "type": "output"}]}}}}

    def respond(method, url, **kwargs):
        body = {"prompt_id": "abc"} if url.endswith("/prompt") else history
        return MagicMock(ok=True, content=png.getvalue(), json=MagicMock(return_value=body))

    with patch.dict(fooocus.config.app, SETTINGS), patch.object(
        fooocus.comfy.requests, "request", side_effect=respond
    ):
        [item] = fooocus.generate_images("coffee", 3, VideoAspect.portrait, str(tmp_path))

    assert item.url.startswith(str(tmp_path))
    assert item.source_info["rendition"]["width"] == 768


def test_unreachable_server_stops_the_task(tmp_path):
    with patch.dict(fooocus.config.app, SETTINGS), patch.object(
        fooocus.comfy.requests, "request", side_effect=requests.ConnectionError()
    ):
        with pytest.raises(fooocus.FooocusImageError, match="Is it running"):
            fooocus.generate_images("coffee", 3, VideoAspect.portrait, str(tmp_path))
