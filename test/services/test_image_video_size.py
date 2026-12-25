"""Images larger than the video are drawn at the size that the video shows them."""

from pathlib import Path

import numpy as np
import pytest
from moviepy import ImageClip, VideoFileClip
from PIL import Image, ImageDraw, ImageOps

from app.models.schema import MaterialInfo, VideoAspect, VideoParams
from app.services import task, video


def _photo(width=2400, height=1800):
    """A picture that looks different everywhere if it is moved, scaled or cropped."""
    red, green = np.meshgrid(np.linspace(0, 255, width), np.linspace(0, 255, height))
    squares = np.add.outer(np.arange(height) // 60, np.arange(width) // 60) % 2 * 255
    return Image.fromarray(np.dstack((red, green, squares)).astype("uint8"))


def _frame_in_video(clip, aspect, fit_mode, time=0):
    """The frame that combine_videos() makes of a clip."""
    width, height = VideoAspect(aspect).to_resolution()
    fitted = video._fit_clip_to_canvas(
        clip, target_width=width, target_height=height, fit_mode=fit_mode
    )
    return fitted.get_frame(time).astype(float)


@pytest.mark.parametrize(
    "aspect,fit_mode,orientation,size",
    [
        ("9:16", "cover", 1, (1080, 1920)),
        ("16:9", "cover", 1, (1920, 1080)),
        ("9:16", "contain", 1, (1080, 810)),
        # A phone that is held upright stores the photo sideways.
        ("9:16", "contain", 6, (1080, 1440)),
    ],
)
def test_task_renders_a_large_photo_at_its_size_in_the_video(
    tmp_path, monkeypatch, aspect, fit_mode, orientation, size
):
    photo = _photo()
    photo.getexif()[274] = orientation
    photo.save(tmp_path / "photo.jpg", quality=95, exif=photo.getexif())
    monkeypatch.setattr(video.utils, "storage_dir", lambda *args, **kwargs: str(tmp_path))
    params = VideoParams(
        video_subject="photo",
        video_source="local",
        video_aspect=aspect,
        video_fit_mode=fit_mode,
        video_materials=[MaterialInfo(provider="local", url="photo.jpg")],
    )
    params.video_clip_duration = 0.1

    (output,) = task.get_video_materials("photo-size", params, [], 1)

    whole_photo = ImageClip(np.asarray(ImageOps.exif_transpose(photo)), duration=1)
    with VideoFileClip(output, audio=False) as clip:
        assert tuple(clip.size) == size
        difference = _frame_in_video(clip, aspect, fit_mode) - _frame_in_video(
            whole_photo, aspect, fit_mode
        )
    assert np.abs(difference).mean() < 4


@pytest.mark.parametrize("aspect,fit_mode", [("9:16", "cover"), ("16:9", "contain")])
def test_zoom_shows_the_same_picture_as_at_the_full_size_of_the_photo(aspect, fit_mode):
    photo = ImageClip(np.asarray(_photo()), duration=3)
    size = video._image_size_in_video(photo.size, aspect, fit_mode)
    full_size = video._smooth_zoom_clip(photo, 0.09)
    zoomed = video._image_clip_at_size(photo, size, 0.09)
    for time in (0, 2.9):
        difference = _frame_in_video(zoomed, aspect, fit_mode, time) - _frame_in_video(
            full_size, aspect, fit_mode, time
        )
        # A picture that is off by a single pixel differs by 1.4 or more.
        assert np.abs(difference).mean() < 1


def test_zoom_of_a_large_image_grows_smoothly():
    image = Image.new("RGB", (1000, 1000), (20, 20, 20))
    ImageDraw.Draw(image).rectangle((200, 200, 799, 799), fill="white")
    zoomed = video._image_clip_at_size(
        ImageClip(np.asarray(image), duration=3), (250, 250), 0.09
    )
    widths = [
        (zoomed.get_frame(index / 30)[125].mean(axis=1) - 20).clip(0).sum() / 235
        for index in range(1, 90)
    ]
    steps = np.diff(widths)
    assert widths[0] == pytest.approx(150, abs=1)
    assert widths[-1] == pytest.approx(150 * 1.09, abs=1)
    assert steps.min() > steps.mean() * 0.5
    assert steps.max() < steps.mean() * 1.5


@pytest.mark.parametrize("motion", ["static", "zoom"])
def test_image_that_fits_into_the_video_is_rendered_as_before(tmp_path, motion):
    source = tmp_path / "small.png"
    _photo(320, 240).save(source)
    output = video.render_image_zoom_video(str(source), 0.1, motion)
    before = Path(output).read_bytes()
    assert video.render_image_zoom_video(str(source), 0.1, motion, "9:16") == output
    assert Path(output).read_bytes() == before


@pytest.mark.parametrize("motion", ["static", "zoom"])
def test_large_transparent_image_is_shown_on_black(tmp_path, motion):
    source = tmp_path / "logo.png"
    # Image editors often store white under transparent pixels.
    image = Image.new("RGBA", (2400, 1800), (255, 255, 255, 0))
    image.paste((0, 0, 200, 255), (900, 0, 1200, 1800))
    image.paste((240, 0, 0, 128), (1200, 0, 1500, 1800))
    image.save(source)
    output = video.render_image_zoom_video(str(source), 0.1, motion, "16:9")
    with VideoFileClip(output, audio=False) as clip:
        assert tuple(clip.size) == (1920, 1080)
        row = clip.get_frame(0)[540].astype(int)
    assert row[400] == pytest.approx((0, 0, 0), abs=8)
    assert row[840] == pytest.approx((0, 0, 200), abs=12)
    assert row[1080] == pytest.approx((120, 0, 0), abs=12)
    # The edge of the logo fades to black, without a white line.
    assert row[600:900, :2].max() < 30


def test_clips_for_different_videos_do_not_replace_each_other(tmp_path):
    source = tmp_path / "photo.png"
    _photo().save(source)
    outputs = {}
    for aspect, fit_mode in (("9:16", "cover"), ("16:9", "cover"), ("9:16", "contain")):
        output = video.render_image_zoom_video(str(source), 0.1, "static", aspect, fit_mode)
        outputs[output] = Path(output).read_bytes()
    assert len(outputs) == 3
    assert all(Path(output).read_bytes() == content for output, content in outputs.items())
