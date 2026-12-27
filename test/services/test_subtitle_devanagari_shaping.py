"""天城文（印地语、马拉地语、梵语等）字幕整形的回归测试。

验证天城文在无 Raqm 的 Pillow 环境下同样经过 khatt（HarfBuzz）整形，
不会出现前置元音（如 ि）错位或连字（如 क्ष）断开的问题，同时保持纯
从左到右字幕不注入多余的方向控制符。
"""

from __future__ import annotations

import functools
import tempfile
import tomllib
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from khatt.video import TextClip as ShapedTextClip
from loguru import logger
from moviepy import ColorClip, TextClip
from PIL import ImageDraw, ImageFont

from app.services import video as vd
from app.services.utils import subtitle_shaping
from app.services.video import wrap_text

FONT_DIR = Path(__file__).resolve().parents[2] / "resource/fonts"
DEFAULT_FONT = str(FONT_DIR / "STHeitiMedium.ttc")
YAHEI_FONT = str(FONT_DIR / "MicrosoftYaHeiBold.ttc")
HINDI_SAMPLE = "इतिहास में ऐसा क्षण आता है"
HINDI_PARAGRAPH = (
    "इतिहास में कभी-कभी ऐसा क्षण आता है जब एक दिव्य अवतारी सत्ता "
    "पूरी वसुधा के उद्धार और हर मनुष्य की चेतना को नए सिरे से गढ़ने के लिए प्रकट होती है"
)
DEVANAGARI_FONT = subtitle_shaping._find_devanagari_fallback_font("इतिहासक्षण", [FONT_DIR])

pytestmark = pytest.mark.filterwarnings("error::khatt.TextOverflowWarning")

requires_devanagari_font = pytest.mark.skipif(
    DEVANAGARI_FONT is None,
    reason="No Devanagari font installed on this host",
)


def ink_box(clip):
    ink = clip.mask.get_frame(0) > 0.5
    ys, xs = np.nonzero(ink)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def ink_width(clip):
    left, _, right, _ = ink_box(clip)
    return right - left


def ink_pixels(clip):
    return int((clip.mask.get_frame(0) > 0.5).sum())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("नमस्ते", True),
        ("इतिहास में ऐसा क्षण आता है", True),
        ("मराठी भाषा", True),
        ("Breaking news: नमस्ते", True),
        ("ꣲ", True),  # Devanagari Extended spacing sign (Lo)
        ("१२३ ४५६", False),  # 仅天城文数字不触发整形
        ("। ॥", False),  # 共享标点 danda 不单独触发整形
        ("Hello world", False),
        ("你好，世界", False),
        ("", False),
        (None, False),
    ],
)
def test_devanagari_script_detection(text, expected):
    assert subtitle_shaping.needs_shaping(text) is expected


def test_devanagari_direction_mark_is_empty_for_ltr():
    assert subtitle_shaping.direction_mark("नमस्ते दुनिया") == ""
    assert subtitle_shaping.direction_mark("Hello नमस्ते world") == ""


def test_non_devanagari_text_still_uses_moviepy_native():
    calls = []

    def native(**kwargs):
        calls.append(kwargs)
        return "native clip"

    kwargs = dict(text="Hello", font=DEFAULT_FONT, font_size=60, color="white")
    assert subtitle_shaping.text_clip(native, **kwargs) == "native clip"
    assert calls == [kwargs]


def test_missing_devanagari_without_fallback_keeps_selected_font(monkeypatch, tmp_path):
    isolated_font = tmp_path / "Charm-Regular.ttf"
    isolated_font.write_bytes((FONT_DIR / "Charm-Regular.ttf").read_bytes())
    monkeypatch.setattr(subtitle_shaping, "_bundled_devanagari_font_dirs", lambda: [])
    monkeypatch.setattr(subtitle_shaping, "_system_devanagari_font_dirs", lambda: [])
    font, fell_back = subtitle_shaping.resolve_font(str(isolated_font), "नमस्ते")
    assert font == str(isolated_font)
    assert fell_back is False
    assert not vd.subtitle_font_supports_text(str(isolated_font), "नमस्ते")


@requires_devanagari_font
def test_font_with_devanagari_glyphs_is_kept():
    assert subtitle_shaping.resolve_font(DEVANAGARI_FONT, HINDI_SAMPLE) == (
        DEVANAGARI_FONT,
        False,
    )


@requires_devanagari_font
def test_font_without_devanagari_falls_back_when_available(monkeypatch, tmp_path):
    # Ensure a clean fonts dir without local Devanagari still resolves system fallback
    # (or falls back via extra_dirs when system dirs are absent).
    fallback_copy = tmp_path / Path(DEVANAGARI_FONT).name
    fallback_copy.write_bytes(Path(DEVANAGARI_FONT).read_bytes())
    default_copy = tmp_path / "STHeitiMedium.ttc"
    default_copy.write_bytes(b"")
    monkeypatch.setattr(subtitle_shaping, "_system_devanagari_font_dirs", lambda: [tmp_path])

    font, fell_back = subtitle_shaping.resolve_font(DEFAULT_FONT, HINDI_SAMPLE)
    assert fell_back is True
    assert Path(font).name == fallback_copy.name
    assert vd.subtitle_font_supports_text(DEFAULT_FONT, HINDI_SAMPLE)


@requires_devanagari_font
def test_devanagari_never_uses_pillow_text_layout(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Pillow text layout must not be used for Devanagari subtitles")

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", forbidden)
    monkeypatch.setattr(ImageDraw.ImageDraw, "multiline_text", forbidden)

    clip = subtitle_shaping.text_clip(
        TextClip,
        text=HINDI_SAMPLE,
        font=DEVANAGARI_FONT,
        font_size=80,
        color="white",
    )
    assert isinstance(clip, ShapedTextClip)
    assert ink_width(clip) > 0


@requires_devanagari_font
def test_devanagari_conjunct_shapes_narrower_than_separated_consonants():
    # "क्ष" (क + virama + ष) shapes into a single conjunct ligature narrower than "क ष".
    conjunct = subtitle_shaping.text_clip(
        TextClip, text="क्ष", font=DEVANAGARI_FONT, font_size=100, color="white"
    )
    separate = subtitle_shaping.text_clip(
        TextClip, text="क ष", font=DEVANAGARI_FONT, font_size=100, color="white"
    )
    assert ink_width(conjunct) < ink_width(separate)


@requires_devanagari_font
def test_devanagari_wraps_without_direction_marks_and_by_shaped_width(monkeypatch):
    basic = functools.partial(ImageFont.truetype, layout_engine=ImageFont.Layout.BASIC)
    monkeypatch.setattr(vd.ImageFont, "truetype", basic)
    max_width = 480
    wrapped, height = wrap_text(HINDI_PARAGRAPH, max_width, font=DEVANAGARI_FONT, fontsize=48)
    lines = wrapped.split("\n")
    assert len(lines) > 1
    assert subtitle_shaping.RLM not in wrapped and subtitle_shaping.LRM not in wrapped
    assert " ".join(lines) == HINDI_PARAGRAPH
    for line in lines:
        assert subtitle_shaping.text_width(line, DEVANAGARI_FONT, 48) <= max_width
    assert height > 0


class _FakeAudio:
    duration = 3

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def close(self):
        pass

    def with_effects(self, _effects):
        return self


@requires_devanagari_font
def test_devanagari_subtitles_route_through_khatt_in_generate_video():
    subtitles = ["Hello world", HINDI_SAMPLE, "你好世界"]
    srt = "".join(
        f"{index}\n00:00:0{index - 1},000 --> 00:00:0{index},000\n{text}\n\n"
        for index, text in enumerate(subtitles, start=1)
    )
    frames = []

    def write(clip, *_args, **_kwargs):
        frames.append(clip.get_frame(1.5))

    params = vd.VideoParams(
        video_subject="test",
        video_aspect="9:16",
        subtitle_enabled=True,
        font_name="STHeitiMedium.ttc",
        font_size=60,
        stroke_width=2,
        bgm_type="",
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
        subtitle_path = Path(tmp_dir) / "subtitle.srt"
        subtitle_path.write_text(srt, encoding="utf-8")
        source = ColorClip((1080, 1920), color=(20, 30, 60), duration=len(subtitles))
        messages = []
        sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
        try:
            with (
                patch.object(vd, "_open_video_clip_quietly", return_value=source),
                patch.object(vd, "AudioFileClip", return_value=_FakeAudio()),
                patch.object(vd, "TextClip", wraps=TextClip) as moviepy_renderer,
                patch.object(
                    subtitle_shaping, "ShapedTextClip", wraps=ShapedTextClip
                ) as khatt_renderer,
                patch.object(vd, "_write_videofile_with_codec_fallback", side_effect=write),
                patch.object(vd, "_get_configured_video_codec", return_value="libx264"),
                patch.object(vd.utils, "font_dir", return_value=str(FONT_DIR)),
            ):
                vd.generate_video(
                    video_path="combined.mp4",
                    audio_path="voice.mp3",
                    subtitle_path=str(subtitle_path),
                    output_file=str(Path(tmp_dir) / "final.mp4"),
                    params=params,
                )
        finally:
            logger.remove(sink)

    khatt_calls = [
        call for call in khatt_renderer.call_args_list if "size" in call.kwargs and "color" in call.kwargs
    ]
    moviepy_calls = [
        call for call in moviepy_renderer.call_args_list if "size" in call.kwargs and "color" in call.kwargs
    ]
    assert [call.kwargs["text"] for call in khatt_calls] == [HINDI_SAMPLE]
    assert [call.kwargs["text"] for call in moviepy_calls] == ["Hello world", "你好世界"]
    assert (frames[0] >= 250).all(axis=2).any()
    assert sum("Devanagari subtitles" in msg for msg in messages) == 1


STYLES = [
    {},
    {"text_background_color": "#000000"},
    {"text_background_color": "#000000", "rounded_subtitle_background": True},
]
STYLE_IDS = ["no-background", "background", "rounded-background"]


def _render_cues(subtitles, frame_times, font_name="STHeitiMedium.ttc", **param_overrides):
    srt = "".join(
        f"{index}\n00:00:0{index - 1},000 --> 00:00:0{index},000\n{text}\n\n"
        for index, text in enumerate(subtitles, start=1)
    )
    frames = []

    def write(clip, *_args, **_kwargs):
        for t in frame_times:
            frames.append(clip.get_frame(t))

    params = vd.VideoParams(
        video_subject="test",
        video_aspect="9:16",
        subtitle_enabled=True,
        font_name=font_name,
        font_size=60,
        stroke_width=2,
        bgm_type="",
        **param_overrides,
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
        subtitle_path = Path(tmp_dir) / "subtitle.srt"
        subtitle_path.write_text(srt, encoding="utf-8")
        source = ColorClip((1080, 1920), color=(20, 30, 60), duration=len(subtitles))
        with (
            patch.object(vd, "_open_video_clip_quietly", return_value=source),
            patch.object(vd, "AudioFileClip", return_value=_FakeAudio()),
            patch.object(
                subtitle_shaping, "ShapedTextClip", wraps=ShapedTextClip
            ) as khatt_renderer,
            patch.object(vd, "_write_videofile_with_codec_fallback", side_effect=write),
            patch.object(vd, "_get_configured_video_codec", return_value="libx264"),
            patch.object(vd.utils, "font_dir", return_value=str(FONT_DIR)),
        ):
            vd.generate_video(
                video_path="combined.mp4",
                audio_path="voice.mp3",
                subtitle_path=str(subtitle_path),
                output_file=str(Path(tmp_dir) / "final.mp4"),
                params=params,
            )
    return frames, khatt_renderer


def test_hindi_renders_using_bundled_font_without_system_fonts(monkeypatch):
    monkeypatch.setattr(subtitle_shaping, "_system_devanagari_font_dirs", lambda: [])
    frames, khatt_renderer = _render_cues([HINDI_SAMPLE], frame_times=[0.5])
    assert (frames[0] >= 250).all(axis=2).any()
    calls = [
        call for call in khatt_renderer.call_args_list if "size" in call.kwargs and "color" in call.kwargs
    ]
    assert len(calls) == 1
    assert Path(calls[0].kwargs["font"]).name == "NotoSansDevanagari-Regular.ttf"


@pytest.mark.filterwarnings("error::khatt.UnsupportedCharacterWarning")
@pytest.mark.parametrize("overrides", STYLES, ids=STYLE_IDS)
def test_arabic_and_hindi_separate_cues_both_render(overrides):
    frames, khatt_renderer = _render_cues(
        ["مرحبا بالعالم", HINDI_SAMPLE], frame_times=[0.5, 1.5], **overrides
    )
    assert (frames[0] >= 250).all(axis=2).any()  # Arabic cue rendered
    assert (frames[1] >= 250).all(axis=2).any()  # Hindi cue rendered (not blank)
    calls = [
        call for call in khatt_renderer.call_args_list if "size" in call.kwargs and "color" in call.kwargs
    ]
    assert len(calls) == 2


@pytest.mark.filterwarnings("error::khatt.UnsupportedCharacterWarning")
def test_arabic_and_hindi_in_same_cue_both_render():
    mixed = "مرحبا इतिहास"
    assert vd.subtitle_font_supports_text(DEFAULT_FONT, mixed)
    mixed_clip = subtitle_shaping.text_clip(
        TextClip, text=mixed, font=DEFAULT_FONT, font_size=80, color="white"
    )
    arabic_only = subtitle_shaping.text_clip(
        TextClip, text="مرحبا", font=DEFAULT_FONT, font_size=80, color="white"
    )
    hindi_only = subtitle_shaping.text_clip(
        TextClip, text="इतिहास", font=DEFAULT_FONT, font_size=80, color="white"
    )
    assert ink_width(mixed_clip) > ink_width(arabic_only)
    assert ink_width(mixed_clip) > ink_width(hindi_only)


@pytest.mark.filterwarnings("error::khatt.UnsupportedCharacterWarning")
@pytest.mark.parametrize(
    ("with_mark", "without_mark"),
    [
        ("مرحبا है", "مرحبا ह"),
        ("مرحبا नमस्ते", "مرحبا नमस्त"),
        ("नमस्ते مرحبا", "नमस्त مرحبا"),
        ("مرحبا है!", "مرحبا ह!"),
        ("مرحبا मैं", "مرحبا म"),
    ],
)
def test_arabic_and_hindi_trailing_vowel_marks_in_same_line_are_not_dropped(
    with_mark, without_mark
):
    assert vd.subtitle_font_supports_text(DEFAULT_FONT, with_mark)
    marked = subtitle_shaping.text_clip(
        TextClip, text=with_mark, font=DEFAULT_FONT, font_size=100, color="white"
    )
    plain = subtitle_shaping.text_clip(
        TextClip, text=without_mark, font=DEFAULT_FONT, font_size=100, color="white"
    )
    # Trailing Devanagari vowel marks (ै/े) sit above the headline and add ink.
    assert ink_box(marked)[1] < ink_box(plain)[1]
    assert ink_pixels(marked) > ink_pixels(plain)


@pytest.mark.filterwarnings("error::khatt.UnsupportedCharacterWarning")
@pytest.mark.parametrize("overrides", STYLES, ids=STYLE_IDS)
def test_arabic_and_hindi_trailing_marks_in_same_cue_through_generate_video(overrides):
    messages = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    try:
        frames, _ = _render_cues(
            ["مرحبا है", "مرحبا नमस्ते"], frame_times=[0.5, 1.5], **overrides
        )
    finally:
        logger.remove(sink)
    assert (frames[0] >= 250).all(axis=2).any()
    assert (frames[1] >= 250).all(axis=2).any()
    assert not any("skipped" in msg for msg in messages)


def test_noto_devanagari_ofl_license_is_bundled_and_packaged():
    license_path = FONT_DIR / "NotoSansDevanagari-OFL.txt"
    assert license_path.is_file()
    license_text = license_path.read_text(encoding="utf-8")
    assert "Copyright 2022 The Noto Project Authors" in license_text
    assert "SIL OPEN FONT LICENSE Version 1.1" in license_text

    pyproject = tomllib.loads((Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8"))
    targets = pyproject["tool"]["hatch"]["build"]["targets"]
    assert (
        targets["wheel"]["force-include"]["resource/fonts/NotoSansDevanagari-OFL.txt"]
        == "app/_assets/resource/fonts/NotoSansDevanagari-OFL.txt"
    )
    assert "/resource/fonts/NotoSansDevanagari-OFL.txt" in targets["sdist"]["include"]
