import shutil
import subprocess

import numpy as np
import pytest
from moviepy import VideoFileClip

from app.models.schema import VideoAspect, VideoParams
from app.services import video


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="native FFmpeg required")
@pytest.mark.parametrize("end", ["00:00:00,750", "00:00:02,000"])
def test_subtitle_cannot_extend_the_picture(tmp_path, monkeypatch, end):
    monkeypatch.setattr(VideoAspect, "to_resolution", lambda self: (320, 180))
    footage, voice, srt, output = (
        tmp_path / name for name in ("red.mp4", "voice.wav", "captions.srt", "out.mp4")
    )
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        "color=red:s=320x180:r=30:d=1", "-f", "lavfi", "-i", "sine=d=1",
        "-map", "0:v", "-c:v", "libx264", str(footage), "-map", "1:a", str(voice),
    ], check=True)
    srt.write_text(f"1\n00:00:00,250 --> {end}\nHello\n", encoding="utf-8")
    params = VideoParams(
        video_subject="caption", subtitle_enabled=True, subtitle_position="center",
        font_name="BeVietnamPro-Bold.ttf", font_size=24, text_fore_color="#FFFFFF",
        bgm_type="",
    )
    video.generate_video(str(footage), str(voice), str(srt), str(output), params)
    with VideoFileClip(str(output), audio=False) as clip:
        assert clip.duration == pytest.approx(1, abs=0.05)
        assert np.max(clip.get_frame(0.1)[:, :, 1]) < 100
        assert np.max(clip.get_frame(0.5)[:, :, 1]) > 180
        assert clip.get_frame(0.95)[0, 0, 0] > 180
