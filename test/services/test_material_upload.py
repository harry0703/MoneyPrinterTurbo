import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from PIL import Image, UnidentifiedImageError

from app.models import const
from app.services import material_upload


class _UnseekableUpload(io.BytesIO):
    def seek(self, *args, **kwargs):
        raise OSError("not seekable")


class _TextUpload(io.BytesIO):
    def read(self, *args, **kwargs):
        return "not binary"


def _image_bytes(image_format: str = "PNG") -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (2, 2), color="red").save(output, format=image_format)
    return output.getvalue()


class TestMaterialUploadService(unittest.TestCase):
    def test_sanitize_filename_strips_paths_and_validates_complete_extension(self):
        self.assertEqual(
            material_upload.sanitize_material_filename(r"C:\videos\clip.MOV"),
            "clip.MOV",
        )
        self.assertEqual(
            material_upload.sanitize_material_filename("../../images/photo.png"),
            "photo.png",
        )

        for filename in ("", ".", "..", "photojpg", "clip.mp4\x00", "clip.exe"):
            with self.subTest(filename=filename):
                with self.assertRaises(material_upload.MaterialUploadError):
                    material_upload.sanitize_material_filename(filename)

    def test_sanitize_filename_rejects_windows_invalid_and_reserved_names(self):
        # bgm.sanitize_upload_filename already applies these Windows rules to the
        # background-music upload. The local material upload also stores its file
        # under a UUID, so the two endpoints must agree on which client-supplied
        # names they accept instead of diverging by platform.
        for filename in (
            "CON.mp4",
            "con.mp4",
            "lpt1.webm",
            "COM¹.mp4",
            "lpt².webm",
            "com³.png",
            "aux.extra.mp4",
            "bad:name.mp4",
            "bad?.mp4",
            "bad<1>.mp4",
            'quote".mp4',
            "pipe|name.mp4",
            "star*.mp4",
        ):
            with self.subTest(filename=filename):
                with self.assertRaises(material_upload.MaterialUploadError):
                    material_upload.sanitize_material_filename(filename)

        # Names that merely contain a reserved word, or an invalid character in
        # the extension-less stem, are still ordinary uploads.
        self.assertEqual(
            material_upload.sanitize_material_filename("console.mp4"), "console.mp4"
        )
        self.assertEqual(
            material_upload.sanitize_material_filename(r"C:\videos\aux-extra.png"),
            "aux-extra.png",
        )

    def test_sanitize_filename_rejects_control_and_bidi_characters(self):
        """控制符与双向控制符会破坏日志和界面上的文件名显示，必须拒绝。"""
        for filename in (
            # C0 控制符（原有行为，此处只作回归保护）
            "clip\x00.mp4",
            "clip\n.mp4",
            "clip\t.mp4",
            # C1 控制符：U+0085 会被部分日志查看器渲染成换行
            "clip\x7f.mp4",
            "clip\x85.mp4",
            "clip\x9b.mp4",
            # 双向文本控制符：U+202E 之后的文本会被反向渲染
            "photo\u202egnp.mp4",
            "clip\u200e.mp4",
            "clip\u2069.mp4",
            # Unicode 行/段分隔符
            "clip\u2028.mp4",
            "clip\u2029.mp4",
        ):
            with self.subTest(filename=filename):
                with self.assertRaises(material_upload.MaterialUploadError):
                    material_upload.sanitize_material_filename(filename)

    def test_sanitize_filename_keeps_printable_unicode_names(self):
        """只拦截控制符和双向控制符，不误伤中文、组合符等正常文件名。"""
        for filename in (
            "用户素材.mp4",
            "my clip.mp4",
            "clip\u00a0.mp4",  # 不换行空格：可直接输入，也不改变显示顺序
            "e\u0301tude.mp4",  # 组合重音符
            "clip\u2019s.mp4",  # 弯引号
            "clip\ufe0f.mp4",  # 变体选择符（Cf，但不影响显示顺序）
            "family\u200d.mp4",  # ZWJ（Cf，emoji 序列依赖它）
        ):
            with self.subTest(filename=filename):
                self.assertEqual(
                    material_upload.sanitize_material_filename(filename), filename
                )

    def test_video_upload_is_chunked_validated_and_atomically_persisted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = io.BytesIO(b"decodable-video-placeholder")
            with (
                patch.object(
                    material_upload, "uploaded_material_dir", return_value=temp_dir
                ),
                patch.object(material_upload, "_validate_video") as validate_video,
                patch.object(
                    material_upload,
                    "uuid4",
                    return_value=UUID("4fca18fc-e734-4f3a-a824-777a40d45c8c"),
                ),
                patch.object(
                    material_upload.os, "replace", wraps=os.replace
                ) as replace,
            ):
                stored_name = material_upload.save_material_upload("clip.MOV", source)

            self.assertEqual(stored_name, "4fca18fce7344f3aa824777a40d45c8c.mov")
            self.assertEqual(
                Path(temp_dir, stored_name).read_bytes(),
                b"decodable-video-placeholder",
            )
            validate_video.assert_called_once()
            replace.assert_called_once()
            self.assertEqual(source.tell(), 0)
            self.assertFalse(
                any(
                    name.startswith(".material-upload-")
                    for name in os.listdir(temp_dir)
                )
            )

    def test_same_original_name_creates_immutable_storage_keys(self):
        generated_uuids = [
            UUID("11111111-1111-4111-8111-111111111111"),
            UUID("22222222-2222-4222-8222-222222222222"),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.object(
                    material_upload, "uploaded_material_dir", return_value=temp_dir
                ),
                patch.object(material_upload, "_validate_video"),
                patch.object(material_upload, "uuid4", side_effect=generated_uuids),
            ):
                first = material_upload.save_material_upload(
                    "shared.mp4", io.BytesIO(b"first")
                )
                second = material_upload.save_material_upload(
                    "shared.mp4", io.BytesIO(b"second")
                )

            self.assertNotEqual(first, second)
            self.assertEqual(Path(temp_dir, first).read_bytes(), b"first")
            self.assertEqual(Path(temp_dir, second).read_bytes(), b"second")

    def test_image_upload_validates_content_and_extension(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(
                material_upload, "uploaded_material_dir", return_value=temp_dir
            ):
                stored_name = material_upload.save_material_upload(
                    "photo.PNG", io.BytesIO(_image_bytes("PNG"))
                )
                with self.assertRaisesRegex(
                    material_upload.MaterialUploadError, "does not match"
                ):
                    material_upload.save_material_upload(
                        "renamed.png", io.BytesIO(_image_bytes("JPEG"))
                    )
                with self.assertRaisesRegex(
                    material_upload.MaterialUploadError, "valid JPEG, PNG, BMP, or WebP"
                ):
                    material_upload.save_material_upload(
                        "broken.jpg", io.BytesIO(b"not-an-image")
                    )

            self.assertTrue(stored_name.endswith(".png"))
            self.assertEqual(len(os.listdir(temp_dir)), 1)

    def test_image_extension_mismatch_reports_detected_format(self):
        # Users hit "does not match" believing their JPG was valid (#1875);
        # the error now names the detected content format so the real
        # mismatch (e.g. PNG bytes in a .jpg file) is obvious.
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(
                material_upload, "uploaded_material_dir", return_value=temp_dir
            ):
                with self.assertRaises(
                    material_upload.MaterialUploadError
                ) as context:
                    material_upload.save_material_upload(
                        "actually-png.jpg", io.BytesIO(_image_bytes("PNG"))
                    )
            message = str(context.exception)
            self.assertIn("does not match", message)
            self.assertIn("PNG", message)
            self.assertIn(".jpg", message)
            self.assertEqual(os.listdir(temp_dir), [])

    def test_truncated_jpeg_is_rejected_before_publishing(self):
        # Pillow's verify() accepts this missing end marker, but decoding the
        # pixels later raises OSError and would fail an otherwise valid task.
        truncated_jpeg = _image_bytes("JPEG")[:-2]
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(
                material_upload, "uploaded_material_dir", return_value=temp_dir
            ):
                with self.assertRaisesRegex(
                    material_upload.MaterialUploadError, "valid JPEG"
                ):
                    material_upload.save_material_upload(
                        "truncated.jpg", io.BytesIO(truncated_jpeg)
                    )
            self.assertEqual(os.listdir(temp_dir), [])

    def test_multi_picture_camera_jpeg_is_accepted(self):
        # Phones and dual-lens cameras embed an MPF index in ordinary .jpg
        # photos; Pillow reports those files as MPO rather than JPEG.
        output = io.BytesIO()
        Image.new("RGB", (4, 4), color="red").save(
            output,
            format="MPO",
            save_all=True,
            append_images=[Image.new("RGB", (2, 2), color="blue")],
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(
                material_upload, "uploaded_material_dir", return_value=temp_dir
            ):
                stored_name = material_upload.save_material_upload(
                    "IMG_0001.JPG", io.BytesIO(output.getvalue())
                )
                with self.assertRaisesRegex(
                    material_upload.MaterialUploadError, "does not match"
                ):
                    material_upload.save_material_upload(
                        "renamed.png", io.BytesIO(output.getvalue())
                    )

            self.assertTrue(stored_name.endswith(".jpg"))
            with Image.open(os.path.join(temp_dir, stored_name)) as image:
                self.assertEqual(image.format, "MPO")
                self.assertEqual(image.size, (4, 4))

    def test_webm_and_bmp_materials_are_accepted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.object(
                    material_upload, "uploaded_material_dir", return_value=temp_dir
                ),
                patch.object(material_upload, "_validate_video") as validate_video,
            ):
                video_name = material_upload.save_material_upload(
                    "clip.webm", io.BytesIO(b"decodable-video-placeholder")
                )
                image_name = material_upload.save_material_upload(
                    "photo.bmp", io.BytesIO(_image_bytes("BMP"))
                )
                webp_name = material_upload.save_material_upload(
                    "photo.webp", io.BytesIO(_image_bytes("WEBP"))
                )

                # The declared extension still has to match the real image format.
                with self.assertRaisesRegex(
                    material_upload.MaterialUploadError, "does not match"
                ):
                    material_upload.save_material_upload(
                        "renamed.bmp", io.BytesIO(_image_bytes("PNG"))
                    )
                with self.assertRaisesRegex(
                    material_upload.MaterialUploadError, "does not match"
                ):
                    material_upload.save_material_upload(
                        "renamed.webp", io.BytesIO(_image_bytes("PNG"))
                    )

            self.assertTrue(video_name.endswith(".webm"))
            self.assertTrue(image_name.endswith(".bmp"))
            self.assertTrue(webp_name.endswith(".webp"))
            validate_video.assert_called_once()
            self.assertEqual(len(os.listdir(temp_dir)), 3)

    def test_supported_extensions_cover_cli_accepted_formats(self):
        cli_accepted_formats = {
            *(f".{extension}" for extension in const.FILE_TYPE_VIDEOS),
            *(f".{extension}" for extension in const.FILE_TYPE_IMAGES),
            ".avi",
            ".flv",
        }
        supported = set(material_upload.SUPPORTED_MATERIAL_EXTENSIONS)

        self.assertTrue(
            cli_accepted_formats.issubset(supported),
            "local material upload must accept every format the CLI accepts; "
            f"missing: {sorted(cli_accepted_formats - supported)}",
        )
        # Every accepted image extension needs a declared Pillow format, otherwise
        # image validation raises instead of returning MaterialUploadError.
        self.assertEqual(
            set(material_upload.SUPPORTED_IMAGE_EXTENSIONS),
            set(material_upload._IMAGE_FORMATS_BY_EXTENSION),
        )

    def test_renamed_image_is_not_accepted_as_video(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.object(
                    material_upload, "uploaded_material_dir", return_value=temp_dir
                ),
                patch.object(material_upload.subprocess, "run") as run,
            ):
                with self.assertRaisesRegex(
                    material_upload.MaterialUploadError, "not an image"
                ):
                    material_upload.save_material_upload(
                        "renamed.mp4", io.BytesIO(_image_bytes("JPEG"))
                    )

            run.assert_not_called()
            self.assertEqual(os.listdir(temp_dir), [])

    def test_empty_unseekable_and_non_binary_uploads_are_cleaned_up(self):
        invalid_sources = (
            (io.BytesIO(b""), "file is empty"),
            (_UnseekableUpload(b"video"), "not seekable"),
            (_TextUpload(b"video"), "must be binary"),
        )
        for source, expected_error in invalid_sources:
            with self.subTest(expected_error=expected_error):
                with tempfile.TemporaryDirectory() as temp_dir:
                    with patch.object(
                        material_upload,
                        "uploaded_material_dir",
                        return_value=temp_dir,
                    ):
                        with self.assertRaisesRegex(
                            material_upload.MaterialUploadError, expected_error
                        ):
                            material_upload.save_material_upload("clip.mp4", source)
                    self.assertEqual(os.listdir(temp_dir), [])
                self.assertEqual(source.tell(), 0)

    def test_per_media_size_limits_are_enforced_and_temp_files_removed(self):
        cases = (
            ("clip.mp4", "MAX_VIDEO_MATERIAL_UPLOAD_BYTES"),
            ("photo.png", "MAX_IMAGE_MATERIAL_UPLOAD_BYTES"),
        )
        for filename, limit_name in cases:
            with self.subTest(filename=filename):
                with tempfile.TemporaryDirectory() as temp_dir:
                    with (
                        patch.object(
                            material_upload,
                            "uploaded_material_dir",
                            return_value=temp_dir,
                        ),
                        patch.object(material_upload, limit_name, 4),
                    ):
                        with self.assertRaisesRegex(
                            material_upload.MaterialUploadError, "exceeds"
                        ):
                            material_upload.save_material_upload(
                                filename, io.BytesIO(b"12345")
                            )
                    self.assertEqual(os.listdir(temp_dir), [])

    def test_validation_failure_and_storage_failure_remove_temp_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.object(
                    material_upload, "uploaded_material_dir", return_value=temp_dir
                ),
                patch.object(
                    material_upload,
                    "_validate_video",
                    side_effect=material_upload.MaterialUploadError("invalid video"),
                ),
            ):
                with self.assertRaises(material_upload.MaterialUploadError):
                    material_upload.save_material_upload(
                        "clip.mp4", io.BytesIO(b"broken")
                    )
            self.assertEqual(os.listdir(temp_dir), [])

        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.object(
                    material_upload, "uploaded_material_dir", return_value=temp_dir
                ),
                patch.object(material_upload, "_validate_video"),
                patch.object(
                    material_upload.os,
                    "replace",
                    side_effect=OSError("disk full"),
                ),
            ):
                with self.assertRaises(material_upload.MaterialServiceError):
                    material_upload.save_material_upload(
                        "clip.mp4", io.BytesIO(b"video")
                    )
            self.assertEqual(os.listdir(temp_dir), [])

    def test_video_validation_uses_configured_ffmpeg_and_video_stream(self):
        completed = SimpleNamespace(returncode=0)
        with (
            patch.object(
                material_upload.Image,
                "open",
                side_effect=UnidentifiedImageError("not an image"),
            ),
            patch.object(
                material_upload.utils,
                "get_ffmpeg_binary",
                return_value="/portable/imageio/ffmpeg",
            ),
            patch.object(
                material_upload.subprocess, "run", return_value=completed
            ) as run,
        ):
            material_upload._validate_video("/tmp/clip.mp4")

        command = run.call_args.args[0]
        self.assertEqual(command[0], "/portable/imageio/ffmpeg")
        self.assertIn("0:V:0", command)
        self.assertIn("-xerror", command)
        self.assertNotIn("ffprobe", " ".join(command).lower())

    def test_video_validation_distinguishes_invalid_media_from_tool_failure(self):
        image_error = UnidentifiedImageError("not an image")
        with patch.object(material_upload.Image, "open", side_effect=image_error):
            with patch.object(
                material_upload.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=1),
            ):
                with self.assertRaises(material_upload.MaterialUploadError):
                    material_upload._validate_video("/tmp/clip.mp4")

            with patch.object(
                material_upload.subprocess,
                "run",
                side_effect=OSError("ffmpeg missing"),
            ):
                with self.assertRaises(material_upload.MaterialServiceError):
                    material_upload._validate_video("/tmp/clip.mp4")

            with patch.object(
                material_upload.subprocess,
                "run",
                side_effect=material_upload.subprocess.TimeoutExpired("ffmpeg", 120),
            ):
                with self.assertRaises(material_upload.MaterialServiceError):
                    material_upload._validate_video("/tmp/clip.mp4")


if __name__ == "__main__":
    unittest.main()
