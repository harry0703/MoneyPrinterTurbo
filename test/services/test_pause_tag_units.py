import unittest

from app.utils import utils


class TestPauseTagUnits(unittest.TestCase):
    def test_spelled_out_millisecond_units(self):
        for tag in ("[pause: 500 milliseconds]", "[pause: 500 millisecond]", "[pause: 500 millis]"):
            with self.subTest(tag=tag):
                self.assertEqual(
                    utils.parse_script_with_pauses(f"Hi. {tag} Bye."),
                    [("speech", "Hi."), ("pause", 0.5), ("speech", "Bye.")],
                )


if __name__ == "__main__":
    unittest.main()
