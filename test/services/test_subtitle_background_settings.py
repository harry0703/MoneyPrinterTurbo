import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from moviepy import ColorClip
import numpy as np
from PIL import ImageFont

from app.models.schema import SubtitleRequest, VideoParams
from app.services import video
from app.utils import utils


def _caption_ink(text, **style):
    """Mask of the red pixels that generate_video draws for one caption."""
    params = VideoParams(**{
        "video_subject": "caption", "font_name": "MicrosoftYaHeiBold.ttc", "font_size": 60,
        "stroke_width": 0, "stroke_color": "#FF0000", "text_fore_color": "#FF0000",
        "bgm_type": "", **style,
    })
    frames = []
    audio = MagicMock(duration=1)
    audio.__enter__.return_value = audio.with_effects.return_value = audio
    with tempfile.TemporaryDirectory() as directory:
        subtitle_path = Path(directory) / "caption.srt"
        subtitle_path.write_text(
            f"1\n00:00:00,000 --> 00:00:01,000\n{text}\n\n", encoding="utf-8"
        )
        with (
            patch.object(
                video, "_open_video_clip_quietly",
                return_value=ColorClip((1080, 1920), color=(0, 90, 0), duration=1),
            ),
            patch.object(video, "AudioFileClip", return_value=audio),
            patch.object(
                video, "_write_videofile_with_codec_fallback",
                side_effect=lambda clip, *_, **__: frames.append(clip.get_frame(0.5)),
            ),
        ):
            video.generate_video(
                "combined.mp4", "voice.mp3", str(subtitle_path),
                str(Path(directory) / "final.mp4"), params,
            )
    red, green = frames[0][..., 0], frames[0][..., 1]
    return (red > 128) & (green < 60)


def _caption_ink_height(text, **style):
    """Height in pixels of the red letters that generate_video draws for one caption."""
    rows = np.where(_caption_ink(text, **style))[0]
    return int(rows.max() - rows.min() + 1)


class TestSubtitleBackgroundSettings(unittest.TestCase):
    def test_subtitle_background_is_disabled_by_default(self):
        """新任务和独立字幕接口都不应在用户未指定时渲染字幕背景。"""
        video_params = VideoParams(video_subject="default subtitle background")
        subtitle_request = SubtitleRequest(video_script="default subtitle background")

        self.assertFalse(video_params.text_background_color)
        self.assertFalse(subtitle_request.text_background_color)

    def test_all_locales_include_subtitle_background_labels(self):
        """
        WebUI 新增字幕背景开关和颜色选择器后，所有已有语言都必须包含对应
        翻译 key，避免某些语言界面直接显示英文内部 key。
        """
        i18n_dir = Path(__file__).parent.parent.parent / "webui" / "i18n"
        required_keys = {
            "Enable Subtitle Background",
            "Subtitle Background Color",
            "Subtitle Colors Are Indistinguishable",
            "Subtitle Font Does Not Support Text",
            "No Voice",
        }

        for locale_file in i18n_dir.glob("*.json"):
            with self.subTest(locale=locale_file.name):
                data = json.loads(locale_file.read_text(encoding="utf-8"))
                translations = data.get("Translation", {})
                missing_keys = required_keys - translations.keys()

                self.assertEqual(missing_keys, set())

    def test_video_params_accepts_disabled_and_colored_subtitle_background(self):
        """
        UI 会根据开关向后端传递 False 或颜色字符串。这里验证 schema 仍然
        接受这两种值，避免后续依赖或类型调整破坏 WebUI 与合成逻辑的契约。
        """
        base_params = {
            "video_subject": "subtitle background smoke",
        }

        disabled_params = VideoParams(
            **base_params,
            text_background_color=False,
        )
        colored_params = VideoParams(
            **base_params,
            text_background_color="#123456",
        )

        self.assertFalse(disabled_params.text_background_color)
        self.assertEqual(colored_params.text_background_color, "#123456")

    def test_background_does_not_cut_words_without_tall_letters(self):
        """A caption shows the same letters with a background as without one."""
        for text in ("we", "more", "gypsy", "Time"):
            plain = _caption_ink_height(text)
            for rounded in (False, True):
                with self.subTest(text=text, rounded=rounded):
                    self.assertEqual(
                        _caption_ink_height(
                            text, text_background_color="#000000",
                            rounded_subtitle_background=rounded,
                        ),
                        plain,
                    )

    def test_full_caption_line_keeps_its_sides(self):
        """The outline and the swashes at the ends of a full line are drawn whole."""
        for text, font_name, stroke_width in (
            ("W" * 15, "MicrosoftYaHeiBold.ttc", 10),
            ("just beyond the far river", "Charm-Regular.ttf", 0),
        ):
            with self.subTest(text=text):
                font_path = str(Path(utils.font_dir()) / font_name)
                # Text widths depend on the layout engine that Pillow finds, so take
                # the largest size that still fits one line (90% of 1080) here.
                for font_size in range(120, 0, -1):
                    font = ImageFont.truetype(font_path, font_size)
                    left, _, right, _ = font.getbbox(text)
                    if right - left <= 972:
                        break
                left, _, right, _ = font.getbbox(text, stroke_width=stroke_width)
                columns = np.where(_caption_ink(
                    text, font_name=font_name, font_size=font_size, stroke_width=stroke_width,
                ))[1]
                self.assertGreaterEqual(columns.max() - columns.min() + 1, right - left - 2)

    def test_visible_text_position_centers_actual_mask_bounds(self):
        """
        TextClip 的画布会包含字体行高和 baseline 空白，直接居中画布会让
        字幕在背景里看起来偏下。这里用一个假 mask 模拟“可见文字像素
        在画布下半部分”的情况，验证 helper 会按真实可见区域重新计算 y。
        """

        class FakeMask:
            def get_frame(self, _):
                mask = np.zeros((46, 100), dtype=float)
                mask[12:46, 10:90] = 1.0
                return mask

        class FakeTextClip:
            w = 100
            h = 46
            mask = FakeMask()

        x, y = video._get_visible_center_position(
            FakeTextClip(), container_width=100, container_height=93
        )

        self.assertEqual(x, 0)
        # 可见像素高度为 34px，放在 93px 容器中应上下各约 29px；
        # 因为 mask 顶部从 12px 开始，所以 TextClip 本身需要向上移动到 18px。
        self.assertEqual(y, 18)

    def test_detects_indistinguishable_subtitle_colors(self):
        invisible_params = VideoParams(
            video_subject="subtitle color validation",
            text_fore_color="#000000",
            text_background_color="#000000",
            stroke_color="#000000",
            stroke_width=1.5,
        )
        different_outline_params = VideoParams(
            video_subject="subtitle color validation",
            text_fore_color="#000000",
            text_background_color="#000000",
            stroke_color="#FFFFFF",
            stroke_width=1.5,
        )
        background_disabled_params = VideoParams(
            video_subject="subtitle color validation",
            text_fore_color="#000000",
            text_background_color=False,
            stroke_color="#000000",
            stroke_width=1.5,
        )

        self.assertTrue(
            video.subtitle_colors_are_indistinguishable(invisible_params)
        )
        self.assertTrue(
            video.subtitle_colors_are_indistinguishable(different_outline_params)
        )
        self.assertFalse(
            video.subtitle_colors_are_indistinguishable(background_disabled_params)
        )

    def test_detects_font_without_chinese_glyphs(self):
        fonts_dir = (
            Path(__file__).parent.parent.parent / "resource" / "fonts"
        )

        self.assertFalse(
            video.subtitle_font_supports_text(
                str(fonts_dir / "BeVietnamPro-Bold.ttf"), "人工智能改变生活"
            )
        )
        self.assertTrue(
            video.subtitle_font_supports_text(
                str(fonts_dir / "MicrosoftYaHeiBold.ttc"), "人工智能改变生活"
            )
        )
        self.assertTrue(
            video.subtitle_font_supports_text(
                str(fonts_dir / "BeVietnamPro-Bold.ttf"), "Artificial intelligence"
            )
        )

    def test_wrap_text_keeps_closing_punctuation_with_text(self):
        """
        中文长句按字符换行时，句号等闭合标点不能独占一行，否则字幕背景
        会被一个单独的小点撑高。这里复现大字号中文长句的边界情况。
        """
        font_path = (
            Path(__file__).parent.parent.parent
            / "resource"
            / "fonts"
            / "MicrosoftYaHeiBold.ttc"
        )

        wrapped_text, _ = video.wrap_text(
            "如果你调整字号，中文笔画也不能被黑色背景遮挡。",
            max_width=1642,
            font=str(font_path),
            fontsize=72,
        )

        self.assertNotIn("\n。", wrapped_text)
        self.assertIn("挡。", wrapped_text)
