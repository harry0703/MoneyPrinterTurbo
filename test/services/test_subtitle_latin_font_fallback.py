"""所选字体缺少拉丁字母（如越南语）时，字幕改用自带的 Be Vietnam Pro。"""

import shutil
import subprocess
import unicodedata
from pathlib import Path
from unittest.mock import patch

import pytest
from moviepy import TextClip

from app.models.schema import VideoAspect, VideoParams
from app.services import video

FONT_DIR = Path(__file__).resolve().parents[2] / "resource/fonts"
DEFAULT_FONT = "STHeitiMedium.ttc"
FALLBACK_FONT = "BeVietnamPro-Bold.ttf"
VIETNAMESE = "Trí tuệ nhân tạo đang thay đổi cuộc sống"


def _drawn_fonts(tmp_path, monkeypatch, subtitles, font_name=DEFAULT_FONT, **style):
    """渲染一条真实短视频，返回交给 MoviePy 绘制的每条字幕及其字体。"""
    monkeypatch.setattr(VideoAspect, "to_resolution", lambda self: (320, 180))
    footage, voice, srt, output = (
        tmp_path / name for name in ("blue.mp4", "voice.wav", "captions.srt", "out.mp4")
    )
    seconds = len(subtitles)
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        f"color=blue:s=320x180:r=10:d={seconds}", "-f", "lavfi", "-i", f"sine=d={seconds}",
        "-map", "0:v", "-c:v", "libx264", str(footage), "-map", "1:a", str(voice),
    ], check=True)
    srt.write_text(
        "".join(
            f"{i}\n00:00:0{i - 1},000 --> 00:00:0{i},000\n{text}\n\n"
            for i, text in enumerate(subtitles, start=1)
        ),
        encoding="utf-8",
    )
    params = VideoParams(
        video_subject="caption", subtitle_enabled=True, font_name=font_name,
        font_size=16, stroke_width=1, bgm_type="", **style,
    )
    with patch.object(video, "TextClip", wraps=TextClip) as renderer:
        video.generate_video(str(footage), str(voice), str(srt), str(output), params)
    assert output.stat().st_size
    return [
        (call.kwargs["text"].replace("\n", " "), Path(call.kwargs["font"]).name)
        for call in renderer.call_args_list
        if "color" in call.kwargs
    ]


needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="native FFmpeg required")


@needs_ffmpeg
@pytest.mark.parametrize("font_name", [DEFAULT_FONT, "MicrosoftYaHeiBold.ttc"])
@pytest.mark.parametrize(
    "text",
    [VIETNAMESE, unicodedata.normalize("NFD", VIETNAMESE), "Știința și viața"],
    ids=["vietnamese", "vietnamese-decomposed", "romanian"],
)
def test_letters_missing_from_the_font_use_the_bundled_one(tmp_path, monkeypatch, font_name, text):
    # 同一条视频只用一种字体，没有缺字的字幕也一起换。
    assert _drawn_fonts(tmp_path, monkeypatch, ["Hello", text], font_name) == [
        ("Hello", FALLBACK_FONT),
        (text, FALLBACK_FONT),
    ]


@needs_ffmpeg
def test_rounded_background_is_measured_with_the_bundled_font(tmp_path, monkeypatch):
    measured = []
    truetype = video.ImageFont.truetype

    def spy(font, size=10, *args, **kwargs):
        if size == 16:
            measured.append(Path(font).name)
        return truetype(font, size, *args, **kwargs)

    monkeypatch.setattr(video.ImageFont, "truetype", spy)
    _drawn_fonts(
        tmp_path, monkeypatch, [VIETNAMESE],
        text_background_color="#000000", rounded_subtitle_background=True,
    )
    assert set(measured) == {FALLBACK_FONT}


@needs_ffmpeg
@pytest.mark.parametrize(
    "subtitles",
    [["Hello world"], ["你好世界"], ["Привет"], [VIETNAMESE, "你好世界"]],
    ids=["english", "chinese", "russian", "vietnamese-and-chinese"],
)
def test_selected_font_is_kept_when_the_bundled_one_is_no_better(tmp_path, monkeypatch, subtitles):
    drawn = _drawn_fonts(tmp_path, monkeypatch, subtitles)
    assert drawn == [(text, DEFAULT_FONT) for text in subtitles]


def test_letters_drawn_by_khatt_do_not_change_the_font():
    font = str(FONT_DIR / DEFAULT_FONT)
    assert video._video_subtitle_font(font, ["مرحبا بالعالم", "สวัสดี", "안녕하세요"]) == font
    assert video._video_subtitle_font(font, []) == font
    assert Path(video._video_subtitle_font(font, ["สวัสดี", VIETNAMESE])).name == FALLBACK_FONT
