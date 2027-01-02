"""Regenerating a task must not use files uploaded for another one."""

import io
import wave
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from app.config import config


WEBUI_MAIN = Path(__file__).parents[2] / "webui" / "Main.py"


def _wav_file(name):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(16000)
        wav_file.writeframes(b"\x00\x01" * 32000)
    return name, output.getvalue(), "audio/wav"


class _Page:
    """A page whose uploaders behave as in a browser.

    The browser keeps the files of an uploader and sends them again on every
    rerun, until a widget with that ID is no longer on the page.
    """

    def __init__(self):
        self.app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        self.app.session_state["ui_language"] = "en"
        self.files = {}
        self.app.run()

    def uploader(self, key):
        return next(item for item in self.app.file_uploader if item.key.startswith(key))

    def upload(self, key, files):
        self.files[self.uploader(key).id] = files
        self.rerun()
        assert self.uploader(key).value

    def rerun(self):
        on_page = {uploader.id: uploader for uploader in self.app.file_uploader}
        self.files = {key: files for key, files in self.files.items() if key in on_page}
        for key, files in self.files.items():
            on_page[key].set_value(files)
        self.app.run()
        assert [str(item.value) for item in self.app.exception] == []

    def restore(self, **params):
        self.app.session_state["task_restore_payload"] = {
            "task_id": "synthetic", "params": {"video_source": "local", **params},
        }
        self.app.run()
        self.rerun()


@contextmanager
def _settings(**ui):
    with (
        patch.object(config, "app", dict(config.app, video_source="local")),
        patch.object(config, "ui", dict(config.ui, language="en", **ui)),
        patch.object(config, "try_save_config", return_value=True),
    ):
        yield


def test_restored_task_does_not_use_the_files_on_the_page():
    with _settings(voice_mode="upload", bgm_type="custom", bgm_volume=0.2):
        page = _Page()
        # Every restore has to empty the page, not only the first one.
        for music in ("first.mp3", "second.mp3"):
            page.upload("local_video_materials_uploader", [("newer.mp4", b"clip", "video/mp4")])
            page.upload("custom_audio_file_uploader", _wav_file("newer-voice.wav"))
            page.upload("custom_bgm_uploader", _wav_file("newer-music.wav"))

            page.restore(custom_audio_file="old.wav", bgm_type="custom", bgm_file=music)

            assert not any(uploader.value for uploader in page.app.file_uploader)
            state = page.app.session_state
            assert state["custom_bgm_file_input"] == music
            # Generate stays blocked until the old clip and voiceover are back.
            assert state["task_restore_upload_requirements"]["local_materials"]
            assert state["task_restore_upload_requirements"]["custom_audio"]


def test_restored_stock_task_does_not_use_the_music_on_the_page():
    with _settings(voice_mode="none", bgm_type="custom", bgm_volume=0.2):
        page = _Page()
        page.upload("custom_bgm_uploader", _wav_file("newer-music.wav"))

        page.restore(
            video_source="pexels", voice_name="no-voice", bgm_type="custom", bgm_file="old.mp3",
        )

        assert not page.uploader("custom_bgm_uploader").value


def test_form_stays_in_place_when_the_restore_notice_goes():
    def form_position():
        return next(
            index for index, block in page.app.main.children.items()
            if getattr(block, "children", None) and block.get("file_uploader")
            and block.get("file_uploader")[0].key.startswith("local_video")
        )

    with _settings(voice_mode="none"):
        page = _Page()
        page.app.session_state["task_restore_payload"] = {
            "task_id": "synthetic", "params": {"video_source": "local", "voice_name": "no-voice"},
        }
        page.app.run()
        assert page.app.success
        position = form_position()

        page.rerun()

        assert not page.app.success
        assert form_position() == position


def test_restored_task_does_not_use_the_voice_example_on_the_page():
    with _settings(voice_mode="tts", tts_server="voxcpm", voice_name="voxcpm:default"):
        page = _Page()
        page.upload("voxcpm_reference_audio_uploader", _wav_file("newer-reference.wav"))
        assert "voxcpm_reference_audio" in page.app.session_state

        page.restore(voice_name="voxcpm:default")

        assert not page.uploader("voxcpm_reference_audio_uploader").value
        assert "voxcpm_reference_audio" not in page.app.session_state


@pytest.mark.parametrize("restored_before", [False, True])
@pytest.mark.parametrize("action", ["preset", "failed restore", "language"])
def test_files_on_the_page_survive_anything_but_a_restore(action, restored_before):
    keys = (
        "local_video_materials_uploader", "custom_audio_file_uploader", "custom_bgm_uploader",
    )
    with _settings(voice_mode="upload", bgm_type="custom", bgm_volume=0.2):
        page = _Page()
        if restored_before:
            page.restore(custom_audio_file="old.wav", bgm_type="custom", bgm_file="old.mp3")
        page.upload(keys[0], [("mine.mp4", b"clip", "video/mp4")])
        page.upload(keys[1], _wav_file("my-voice.wav"))
        page.upload(keys[2], _wav_file("my-music.wav"))

        if action == "preset":
            page.app.session_state["settings_preset_payload"] = {
                "video_source": "local", "bgm_type": "custom", "custom_audio_file": "old.wav",
            }
            page.app.run()
            page.rerun()
        elif action == "failed restore":
            page.app.session_state["task_restore_payload"] = {
                "task_id": "synthetic", "params": {"video_source": "removed-provider"},
            }
            page.app.run()
            assert page.app.error
            page.rerun()
        else:
            page.app.selectbox(key="top_language_code_selector").set_value("zh")
            page.rerun()
            assert page.app.session_state["ui_language"] == "zh"

        assert all(page.uploader(key).value for key in keys)
