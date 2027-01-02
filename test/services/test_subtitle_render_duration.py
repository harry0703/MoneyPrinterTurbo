import shutil
import subprocess

import pytest
from moviepy import VideoFileClip

from app.models.schema import VideoAspect, VideoParams
from app.services import video


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="native FFmpeg required")
@pytest.mark.parametrize("start,end,visible_frames", [
    ("00:00:00,030", "00:00:00,300", range(1, 9)),   # frame 9 is the cue end
    ("00:00:00,250", "00:00:00,750", range(8, 23)),  # end falls between frames
    ("00:00:00,250", "00:00:02,000", range(8, 30)),  # cue outlasts the footage
])
def test_subtitle_respects_cue_and_picture_end(
    tmp_path, monkeypatch, start, end, visible_frames
):
    monkeypatch.setattr(VideoAspect, "to_resolution", lambda self: (320, 180))
    footage, voice, srt, output = (
        tmp_path / name for name in ("red.mp4", "voice.wav", "captions.srt", "out.mp4")
    )
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        "color=red:s=320x180:r=30:d=1", "-f", "lavfi", "-i", "sine=d=1",
        "-map", "0:v", "-c:v", "libx264", str(footage), "-map", "1:a", str(voice),
    ], check=True)
    srt.write_text(f"1\n{start} --> {end}\nHello\n", encoding="utf-8")
    params = VideoParams(
        video_subject="caption", subtitle_enabled=True, subtitle_position="center",
        font_name="BeVietnamPro-Bold.ttf", font_size=24, text_fore_color="#FFFFFF",
        bgm_type="",
    )
    video.generate_video(str(footage), str(voice), str(srt), str(output), params)
    with VideoFileClip(str(output), audio=False) as clip:
        assert clip.duration == pytest.approx(1, abs=0.05)
        for index, frame in enumerate(clip.iter_frames(fps=30)):
            green = frame[:, :, 1].max()
            if index in visible_frames:
                assert green > 180, index
            else:
                assert green < 100, index
        assert clip.get_frame(0.95)[0, 0, 0] > 180
