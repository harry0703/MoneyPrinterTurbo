import numpy as np
import pytest
from moviepy import VideoFileClip
from PIL import Image

from app.services.video import close_clip, render_image_zoom_video

# The color pngquant stores under fully transparent pixels.
HIDDEN = (71, 112, 76)


def _palette_png(path):
    image = Image.new("P", (64, 32))
    image.putpalette([*HIDDEN, 255, 140, 0, 180, 180, 180])
    image.paste(1, (16, 0, 32, 32))
    image.paste(2, (32, 0, 64, 32))
    image.save(path, transparency=bytes([0, 255, 128]))


def _color_key_png(path, mode, hidden, visible):
    image = Image.new(mode, (64, 32), hidden)
    image.paste(visible, (16, 0, 64, 32))
    image.save(path, transparency=hidden)


def _rendered_pixels(path, *columns):
    clip = VideoFileClip(render_image_zoom_video(str(path), 0.1), audio=False)
    try:
        frame = clip.get_frame(0)
        return [tuple(int(value) for value in frame[16, x]) for x in columns]
    finally:
        close_clip(clip)


def test_palette_png_transparency_is_rendered(tmp_path):
    source = tmp_path / "logo.png"
    _palette_png(source)
    transparent, opaque, half = _rendered_pixels(source, 6, 24, 48)
    # Transparent pixels show the renderer's black canvas, as in an RGBA PNG.
    assert max(transparent) <= 12
    assert opaque == pytest.approx((255, 140, 0), abs=12)
    assert half == pytest.approx((90, 90, 90), abs=8)


@pytest.mark.parametrize(
    "mode,hidden,visible", [("L", 200, 90), ("RGB", HIDDEN, (90, 90, 90))]
)
def test_color_key_png_transparency_is_rendered(tmp_path, mode, hidden, visible):
    source = tmp_path / "logo.png"
    _color_key_png(source, mode, hidden, visible)
    transparent, opaque = _rendered_pixels(source, 6, 40)
    assert max(transparent) <= 12
    assert opaque == pytest.approx((90, 90, 90), abs=8)


@pytest.mark.parametrize("key,neighbor,gray", [(32768, 32769, 128), (65535, 65534, 255)])
def test_grayscale_png_matches_transparency_before_reducing_to_eight_bits(
    tmp_path, key, neighbor, gray
):
    source = tmp_path / "logo16.png"
    # Both samples round to the same shade. Only the exact key is transparent.
    pixels = np.full((32, 64), key, dtype=np.uint16)
    pixels[:, 32:] = neighbor
    Image.fromarray(pixels).save(source, transparency=key)

    transparent, opaque = _rendered_pixels(source, 16, 48)
    assert max(transparent) <= 12
    assert opaque == pytest.approx((gray, gray, gray), abs=8)
