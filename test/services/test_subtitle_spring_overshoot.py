from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from moviepy import ColorClip, ImageClip
from PIL import ImageFont

from app.models.schema import VideoParams
from app.services import video
from app.utils import utils


def _draw(tmp_path, text, animation, *, font_size, bg, rounded, position):
    """Draw production caption layers over green without encoding or a TTS call."""
    srt = tmp_path / "caption.srt"
    srt.write_text(f"1\n00:00:00,000 --> 00:00:01,000\n{text}\n\n", encoding="utf-8")
    params = VideoParams(
        video_subject="Spring caption", video_aspect="9:16",
        font_name="MicrosoftYaHeiBold.ttc", font_size=font_size,
        text_fore_color="#FF0000", stroke_color="#FF0000", stroke_width=10,
        text_background_color=bg, rounded_subtitle_background=rounded,
        subtitle_position=position, custom_position=25, subtitle_animation=animation,
        bgm_type="",
    )
    frames = []
    audio = MagicMock(duration=1)
    audio.__enter__.return_value = audio.with_effects.return_value = audio
    with (
        patch.object(video, "_open_video_clip_quietly",
                     return_value=ColorClip((1080, 1920), color=(0, 255, 0), duration=1)),
        patch.object(video, "AudioFileClip", return_value=audio),
        patch.object(
            video, "_write_videofile_with_codec_fallback",
            side_effect=lambda clip, *_, **__: frames.extend(
                clip.get_frame(t) for t in (0, 1/30, 2/30, 8/30)
            ),
        ),
    ):
        assert video.generate_video("combined.mp4", "voice.wav", str(srt),
                                    str(tmp_path / "final.mp4"), params)
    return frames


def _bounds(mask):
    y, x = np.where(mask)
    return np.array([x.min(), y.min(), x.max(), y.max()])


def _dimensions(bounds):
    return bounds[2:] - bounds[:2] + 1


@pytest.mark.parametrize("position,bg,rounded", [
    ("bottom", "#000000", True),
    ("top", "#000000", False),
    ("two_thirds_bottom", "#000000", True),
    ("center", "#000000", True),
    ("custom", "#000000", True),
    ("bottom", False, False),
])
def test_spring_keeps_caption_and_background_while_overshooting(
    tmp_path, position, bg, rounded
):
    # Short ordinary word: the backing box has enough room in the picture, so
    # the spring should expand both the lettering and backing around one center.
    style = dict(font_size=60, bg=bg, rounded=rounded, position=position)
    _, early, peak, settled = _draw(tmp_path, "Reading now", "pop_spring", **style)
    static = _draw(tmp_path, "Reading now", "none", **style)[-1]
    np.testing.assert_array_equal(settled, static)
    scale = video._get_subtitle_spring_scale(2/30, 0.18)
    assert scale > 1.05
    rest = _bounds(settled[..., 1] < 200)
    expanded = _bounds(peak[..., 1] < 200)
    difference = np.abs(_dimensions(expanded) - _dimensions(rest) * scale)
    assert np.max(difference) <= 3, (rest, expanded, difference)
    # The pop scales about the same center as the settled caption.
    assert np.max(np.abs(expanded[:2] + expanded[2:] - rest[:2] - rest[2:])) <= 3
    assert np.all(_dimensions(_bounds(early[..., 1] < 200)) < _dimensions(rest))
    if rounded:
        # Enlarged corner should remain round, not be cut into a vertical edge.
        x, y = expanded[:2]
        assert peak[y, x, 1] == 255


def test_spring_does_not_cut_end_letters_inside_rounded_background(tmp_path):
    # Choose a size from the normal WebUI slider that nearly fills the rounded
    # backing box; depends on the installed font's metrics.
    font_path = str(Path(utils.font_dir()) / "MicrosoftYaHeiBold.ttc")
    text = "日日日日日日日日日"
    for font_size in range(100, 29, -1):
        font = ImageFont.truetype(font_path, font_size)
        left, _, right, _ = font.getbbox(text)
        if right - left + 2 * int(font_size * .4) <= 972:
            break
    _, _, peak, settled = _draw(
        tmp_path, text, "pop_spring", font_size=font_size, bg="#000000",
        rounded=True, position="center",
    )
    rest = _bounds(settled[..., 0] > 180)
    expanded = _bounds(peak[..., 0] > 180)
    scale = video._get_subtitle_spring_scale(2/30, 0.18)
    expected_width = _dimensions(rest)[0] * scale
    assert abs(_dimensions(expanded)[0] - expected_width) <= 3


def test_spring_crops_only_at_the_actual_picture_edge():
    # A short word cue placed at the picture's edge: the enlarged layer is
    # still complete before composition, while the picture itself clips it.
    size = (100, 60)
    duration = 0.12
    t = 0.04
    clip = (
        ImageClip(np.full((size[1], size[0], 3), 255, dtype=np.uint8), duration=duration)
        .with_mask(ImageClip(np.ones((size[1], size[0])), is_mask=True, duration=duration))
        .with_position((0, 0))
    )
    animated = video._apply_subtitle_spring_animation(clip, duration)
    scale = video._get_subtitle_spring_scale(t, duration)
    assert scale > 1
    width, height = (round(side * scale) for side in size)
    # The frame and its mask expand by exactly the same amount.
    assert animated.get_frame(t).shape == (height, width, 3)
    assert animated.mask.get_frame(t).shape == (height, width)
    x, y = animated.pos(t)
    assert x < 0 and y < 0
    assert (x + width//2, y + height//2) == (size[0]//2, size[1]//2)
    composed = video.video_effects.OpaqueCompositeVideoClip([animated], size=(200, 200))
    try:
        visible = np.any(composed.get_frame(t), axis=2)
        expected = np.zeros((200, 200), dtype=bool)
        expected[:y+height, :x+width] = True
        np.testing.assert_array_equal(visible, expected)
    finally:
        composed.close()
        animated.close()
        clip.close()
