import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from scripts.pixeldojo.__main__ import prepare


class Charges(unittest.TestCase):
    def test_refuse(self):
        client = Mock()
        for options in [
            {"prompt": "boat"},
            {"prompt": "boat", "seconds": 21, "approve": True},
            {"job_id": "../bad"},
        ]:
            with self.assertRaises(ValueError):
                prepare(client, **options)
        client.submit.assert_not_called()
        client.status.assert_not_called()

    def test_routes(self):
        for video, image, model in [
            (False, None, "p-image"),
            (False, "a.jpg", "p-image-edit"),
            (True, None, "p-video"),
            (True, "a.jpg", "p-video"),
        ]:
            client = Mock()
            client.submit.return_value = {"jobId": "job_example"}
            client.wait.side_effect = TimeoutError
            with self.assertRaises(TimeoutError):
                prepare(client, prompt="boat", approve=True, image=image, video=video)
            client.submit.assert_called_once()
            self.assertEqual(client.submit.call_args.args[0], model)

    def test_resume_material_without_charge(self):
        client = Mock()
        client.status.return_value = {"jobId": "job_fixture"}

        def download(url, path):
            path.write_bytes(bytes.fromhex("ffd8ff") + b"fixture")
            return path

        client.download.side_effect = download
        with (
            TemporaryDirectory() as tmp,
            patch("scripts.pixeldojo.__main__.utils.storage_dir", return_value=tmp),
        ):
            item = prepare(client, job_id="job_fixture")
            self.assertEqual(item["provider"], "local")
            self.assertEqual(Path(item["url"]).name, "pixeldojo_job_fixture.jpg")
            self.assertTrue(Path(item["url"]).is_file())
        client.submit.assert_not_called()
        client.status.assert_called_once_with("job_fixture")


if __name__ == "__main__":
    unittest.main()
