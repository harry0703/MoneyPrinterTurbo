import os
from unittest.mock import patch
import pytest
import cli
from app.models.schema import VideoParams


@pytest.mark.parametrize("stage", ["script", "terms"])
def test_text_only_stage_ignores_unused_custom_audio_and_bgm_paths(stage):
    params = VideoParams(
        video_subject="Coffee",
        custom_audio_file="missing.wav",
        bgm_type="custom",
        bgm_file="missing.mp3",
    )
    with (
        patch.object(
            cli,
            "_resolve_cli_file",
            side_effect=AssertionError("unused audio was opened"),
        ),
        patch(
            "app.services.bgm.resolve_bgm_file",
            side_effect=AssertionError("unused music was opened"),
        ),
    ):
        assert cli._validate_cli_files(params, stage) == ("", [])


@pytest.mark.parametrize("stage", ["audio", "subtitle", "materials"])
def test_non_video_stage_does_not_require_unused_background_music(stage):
    params = VideoParams(
        video_subject="Coffee", bgm_type="custom", bgm_file="missing.mp3"
    )
    with patch(
        "app.services.bgm.resolve_bgm_file",
        side_effect=AssertionError("unused music was opened"),
    ):
        assert cli._validate_cli_files(params, stage) == ("", [])


def test_video_stage_still_validates_background_music():
    params = VideoParams(
        video_subject="Coffee",
        bgm_type="custom",
        bgm_file="missing.mp3",
        subtitle_enabled=False,
    )
    with patch(
        "app.services.bgm.resolve_bgm_file", side_effect=ValueError("missing music")
    ):
        with pytest.raises(ValueError, match="background music"):
            cli._validate_cli_files(params, "video")


@pytest.mark.parametrize("font_name", [os.path.join("Brand", "OnlyNested.ttf"), "x.ttf"])
def test_video_stage_preserves_relative_font_path(tmp_path, font_name):
    font_dir = tmp_path / "fonts"
    font_path = font_dir / font_name
    font_path.parent.mkdir(parents=True)
    font_path.touch()
    params = VideoParams(
        video_subject="Coffee",
        font_name=font_name,
        subtitle_enabled=True,
    )
    with patch("app.utils.utils.font_dir", return_value=str(font_dir)):
        assert cli._validate_cli_files(params, "video") == ("", [])
    assert params.font_name == font_name
