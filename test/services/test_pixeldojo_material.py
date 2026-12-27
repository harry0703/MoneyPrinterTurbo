import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PIL import Image

from app.services.material_upload import MaterialUploadError
from scripts.pixeldojo.__main__ import prepare
from scripts.pixeldojo.pixeldojo_client import PixelDojo, PixelDojoError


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
            Image.new("RGB", (4, 4)).save(path, "JPEG")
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


    def test_bad_download_preserves_existing_asset(self):
        client = Mock()
        client.status.return_value = {"jobId": "job_fixture"}
        with (
            TemporaryDirectory() as tmp,
            patch("scripts.pixeldojo.__main__.utils.storage_dir", return_value=tmp),
        ):
            for ext, data in [
                (".jpg", bytes.fromhex("ffd8ff") + b"fixture"),
                (".mp4", b"0000ftypisom"),
            ]:
                def download(url, path):
                    path.write_bytes(data)
                    return path

                client.download.side_effect = download
                dest = Path(tmp) / ("pixeldojo_job_fixture" + ext)
                dest.write_bytes(b"keep")
                with self.assertRaises(MaterialUploadError):
                    prepare(client, job_id="job_fixture")
                self.assertEqual(dest.read_bytes(), b"keep")

    @patch("scripts.pixeldojo.pixeldojo_client.time.sleep")
    def test_poll_must_keep_original_id(self, sleep):
        for status in ("pending", "completed"):
            for receipt in ({}, {"jobId": "job_other"}):
                client = Mock(spec=PixelDojo)
                client.wait.side_effect = lambda job, **kw: PixelDojo.wait(client, job, **kw)
                client.status.side_effect = [
                    {"jobId": "job_fixture", "status": status},
                    dict(receipt, status="completed", output={"images": ["https://example.org/x.jpg"]}),
                ]
                with self.assertRaisesRegex(PixelDojoError, "Unexpected job receipt"):
                    prepare(client, job_id="job_fixture")
                client.download.assert_not_called()
                client.submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
