"""A still image fills the selected clip duration at every playback speed."""

from unittest.mock import patch

import pytest
from moviepy import VideoFileClip
from PIL import Image

from app.models.schema import MaterialInfo, VideoAspect, VideoParams
from app.providers.material import image as image_provider
from app.services import material, task, video


@pytest.fixture
def photos(tmp_path):
    colors = {"red.png": (220, 0, 0), "blue.png": (0, 0, 220)}
    for name, color in colors.items():
        Image.new("RGB", (480, 480), color).save(tmp_path / name)
    with patch.object(video.utils, "storage_dir", return_value=str(tmp_path)):
        yield [MaterialInfo(provider="local", url=name) for name in colors]


def _photo_materials(photos, speed, motion="static"):
    params = VideoParams(
        video_subject="photos", video_source="local", video_materials=photos,
        video_clip_duration=1, video_clip_speed=speed, image_motion=motion,
    )
    return task.get_video_materials("image-speed-test", params, [], 2)


@pytest.mark.parametrize("speed", [None, 0.5, 1.0, 1.25, 1.5, 2.0])
def test_two_photos_each_fill_their_clip_without_repeating(photos, tmp_path, speed):
    paths = _photo_materials(photos, speed)
    output = tmp_path / "combined.mp4"
    with (
        patch.object(video, "AudioFileClip") as audio,
        patch.object(video, "_get_configured_video_codec", return_value="libx264"),
        patch.object(VideoAspect, "to_resolution", return_value=(64, 64)),
    ):
        audio.return_value.duration = 2.0
        video.combine_videos(
            str(output), paths, "voice.mp3", video_aspect=VideoAspect.square,
            video_concat_mode="sequential", max_clip_duration=1, clip_speed=speed,
        )
    with VideoFileClip(str(output), audio=False) as clip:
        shown = ["red" if f[32, 32][0] > f[32, 32][2] else "blue" for f in clip.iter_frames()]
    assert shown == ["red"] * 30 + ["blue"] * 30


def test_normal_and_slower_speeds_reuse_the_rendered_photo(photos):
    names = [photo.url for photo in photos]
    rendered = []
    for speed in (None, 0.5, 1.0):
        for photo, name in zip(photos, names):
            photo.url = name
        rendered.append(_photo_materials(photos, speed, "zoom"))
    assert rendered[0] == rendered[1] == rendered[2]


@pytest.mark.parametrize(("speed", "seconds"), [(0.5, 5), (1.0, 5), (1.25, 188 / 30), (2.0, 10)])
def test_faster_playback_buys_no_extra_images(tmp_path, speed, seconds):
    def generate(search_term, minimum_duration, **_kwargs):
        return [MaterialInfo(
            provider="openai_image", url=str(tmp_path / f"{search_term}.png"),
            duration=minimum_duration,
        )]

    with (
        patch.object(image_provider, "generate_images_openai", side_effect=generate) as buy,
        patch.object(video, "render_image_zoom_video", return_value="image.mp4") as render,
        patch.object(material, "_persist_material_sources"),
    ):
        paths = material.download_videos(
            "image-speed-test", ["one", "two", "three", "four"], source="openai_image",
            audio_duration=10, max_clip_duration=5, clip_speed=speed,
        )
    assert buy.call_count == len(paths) == 2
    assert render.call_args.args[1] == pytest.approx(seconds)
