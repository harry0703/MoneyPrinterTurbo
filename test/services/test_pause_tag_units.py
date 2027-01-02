import unittest

from app.utils import utils


class TestPauseTagUnits(unittest.TestCase):
    def test_local_milliseconds_use_the_same_scale_as_ms(self):
        for tag in ("[ポーズ500ミリ秒]", "（一時停止：５００ミリ秒）", "[일시중지: 500밀리초]", "[停顿: 500毫秒]"):
            with self.subTest(tag=tag):
                self.assertEqual(
                    utils.parse_script_with_pauses(f"A{tag}B"),
                    [("speech", "A"), ("pause", 0.5), ("speech", "B")],
                )

    def test_traditional_chinese_keywords(self):
        for tag in ("[停頓: 2秒]", "（暫停：２秒）", "【靜音 2s】", "[停頓2秒]"):
            with self.subTest(tag=tag):
                self.assertEqual(
                    utils.parse_script_with_pauses(f"大家好{tag}再見"),
                    [("speech", "大家好"), ("pause", 2.0), ("speech", "再見")],
                )
                self.assertEqual(utils.remove_pause_tags(f"大家好{tag}再見"), "大家好 再見")

    def test_traditional_chinese_keyword_inside_other_text_is_no_tag(self):
        text = "請[暫停一下]再說"
        self.assertEqual(utils.parse_script_with_pauses(text), [("speech", text)])

    def test_spelled_out_chinese_seconds(self):
        for tag in ("[停顿: 2秒钟]", "[暂停2秒钟]", "（停頓：2秒鐘）"):
            with self.subTest(tag=tag):
                self.assertEqual(
                    utils.parse_script_with_pauses(f"A{tag}B"),
                    [("speech", "A"), ("pause", 2.0), ("speech", "B")],
                )

    def test_local_milliseconds_use_the_existing_pause_limits(self):
        self.assertEqual(utils.parse_script_with_pauses("[ポーズ: 1ミリ秒]"), [("pause", 0.1)])
        self.assertEqual(utils.parse_script_with_pauses("[정지: 0밀리초]"), [])

    def test_fullwidth_pause_arguments_preserve_surrounding_text(self):
        for tag, seconds in (
            ("（停顿：１．５秒）", 1.5),
            ("【暂停：０．２５秒】", 0.25),
            ("［pause：５００ｍｓ］", 0.5),
            ("【ポーズ：２Ｓ】", 2.0),
            ("（pausa：０，５ｓ）", 0.5),
        ):
            with self.subTest(tag=tag):
                self.assertEqual(
                    utils.parse_script_with_pauses(f"Ａ{tag}Ｂ"),
                    [("speech", "Ａ"), ("pause", seconds), ("speech", "Ｂ")],
                )

    def test_fullwidth_pause_arguments_keep_numeric_validation(self):
        for value in ("－２秒", "１，０００ｍｓ", "①秒", "２²秒"):
            with self.subTest(value=value):
                self.assertEqual(
                    utils.parse_script_with_pauses(f"A【停顿：{value}】B"),
                    [("speech", "A"), ("speech", "B")],
                )

    def test_spelled_out_millisecond_units(self):
        for tag in ("[pause: 500 milliseconds]", "[pause: 500 millisecond]", "[pause: 500 millis]"):
            with self.subTest(tag=tag):
                self.assertEqual(
                    utils.parse_script_with_pauses(f"Hi. {tag} Bye."),
                    [("speech", "Hi."), ("pause", 0.5), ("speech", "Bye.")],
                )

    def test_decimal_without_a_leading_zero(self):
        for tag, seconds in (
            ("[pause: .5s]", 0.5),
            ("[pause .75 seconds]", 0.75),
            ("[silence: +.5]", 0.5),
            ("（停顿：．５秒）", 0.5),
        ):
            with self.subTest(tag=tag):
                self.assertEqual(
                    utils.parse_script_with_pauses(f"Hi. {tag} Bye."),
                    [("speech", "Hi."), ("pause", seconds), ("speech", "Bye.")],
                )

    def test_decimal_without_a_leading_zero_keeps_numeric_validation(self):
        for value in (".", ".s", "-.5s", "1..5s"):
            with self.subTest(value=value):
                self.assertEqual(
                    utils.parse_script_with_pauses(f"Hi. [pause: {value}] Bye."),
                    [("speech", "Hi."), ("speech", "Bye.")],
                )


if __name__ == "__main__":
    unittest.main()
