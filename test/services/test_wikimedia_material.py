"""Unit tests for the zero-key Wikimedia Commons material provider."""

import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from app.models.schema import ImageMotion, MaterialInfo, VideoAspect
from app.services import material, wikimedia


def _commons_page(
    *,
    pageid: int,
    index: int,
    title: str,
    mediatype: str,
    mime: str,
    url: str,
    width: int,
    height: int,
    license_short: str,
    duration: float | None = None,
    thumburl: str | None = None,
    copyrighted: str = "False",
    artist: str = "Commons Author",
    size: int | None = None,
    attribution_required: str | None = None,
    license_url: str | None = None,
) -> dict:
    info = {
        "mediatype": mediatype,
        "mime": mime,
        "url": url,
        "width": width,
        "height": height,
        "descriptionurl": f"https://commons.wikimedia.org/wiki/{title}?token=drop",
        "extmetadata": {
            "LicenseShortName": {"value": license_short},
            "Copyrighted": {"value": copyrighted},
            "Artist": {"value": f"<span>{artist}</span>"},
        },
    }
    if attribution_required is not None:
        info["extmetadata"]["AttributionRequired"] = {"value": attribution_required}
    if license_url is not None:
        info["extmetadata"]["LicenseUrl"] = {"value": license_url}
    if duration is not None:
        info["duration"] = duration
    if size is not None:
        info["size"] = size
    if thumburl is not None:
        info["thumburl"] = thumburl
    return {
        "pageid": pageid,
        "index": index,
        "title": title,
        "imageinfo": [info],
    }


class TestWikimediaCommonsProvider(unittest.TestCase):
    def test_attribution_free_license_filtering(self):
        for safe_lic in (
            "Public domain",
            "Public domain mark",
            "PD-US",
            "PD-old-100",
            "CC0",
            "CC Zero",
        ):
            ok, _ = wikimedia.is_attribution_free_license(
                {"LicenseShortName": {"value": safe_lic}}
            )
            self.assertTrue(ok, f"Expected explicit PD/CC0 license to pass: {safe_lic}")

        for unsafe_lic in (
            "CC BY 4.0",
            "CC BY-SA 3.0",
            "CC BY-NC 4.0",
            "CC BY-NC-SA 3.0",
            "CC BY-ND 4.0",
            "Fair use",
            "All rights reserved",
            "Non-commercial",
            "No restrictions",
            "No known copyright restrictions",
            "Not in public domain",
            "Public domain / CC BY-SA 4.0",
            "",
        ):
            ok, _ = wikimedia.is_attribution_free_license(
                {"LicenseShortName": {"value": unsafe_lic}, "Copyrighted": {"value": "True"}}
            )
            self.assertFalse(ok, f"Expected non-PD/CC0 license to fail: {unsafe_lic}")

    def test_license_filter_rejects_ambiguous_and_conflicting_metadata(self):
        ambiguous = (
            "No restrictions",
            "No known copyright restrictions",
            "Not in public domain",
            "Public domain, but attribution required",
        )
        for label in ambiguous:
            ok, _ = wikimedia.is_attribution_free_license(
                {
                    "LicenseShortName": {"value": label},
                    "Copyrighted": {"value": "False"},
                }
            )
            self.assertFalse(ok, f"Expected ambiguous license to fail: {label}")

        conflicting = (
            {"AttributionRequired": {"value": "True"}},
            {"Copyrighted": {"value": "True"}},
            {"License": {"value": "CC BY-SA 4.0"}},
            {"UsageTerms": {"value": "Attribution required"}},
            {"LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0/"}},
        )
        for extra in conflicting:
            metadata = {"LicenseShortName": {"value": "Public domain"}, **extra}
            ok, _ = wikimedia.is_attribution_free_license(metadata)
            self.assertFalse(ok, f"Expected conflicting metadata to fail: {extra}")

        # A CC BY URL alone (or with a generic/unknown text label) must not pass.
        ok, _ = wikimedia.is_attribution_free_license(
            {"LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0/"}}
        )
        self.assertFalse(ok)
        ok, _ = wikimedia.is_attribution_free_license(
            {
                "LicenseShortName": {"value": "unknown"},
                "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0/"},
            }
        )
        self.assertFalse(ok)

        ok, _ = wikimedia.is_attribution_free_license(
            {
                "LicenseShortName": {"value": "CC0"},
                "LicenseUrl": {
                    "value": "https://creativecommons.org/publicdomain/zero/1.0/"
                },
                "Copyrighted": {"value": "False"},
                "AttributionRequired": {"value": "False"},
            }
        )
        self.assertTrue(ok)

    def test_conflicting_license_url_rejected_for_images_and_videos(self):
        # Harry's synthetic case: CC BY URL with no/PD text metadata must not pass.
        by_url = "https://creativecommons.org/licenses/by/4.0/"
        video_payload = {
            "query": {
                "pages": {
                    "1": _commons_page(
                        pageid=1, index=1, title="File:BadUrl.webm", mediatype="VIDEO", mime="video/webm",
                        url="https://upload.wikimedia.org/bad.webm", width=1080, height=1920, duration=10.0,
                        license_short="Public domain", license_url=by_url,
                    ),
                    "2": _commons_page(
                        pageid=2, index=2, title="File:NoLabel.webm", mediatype="VIDEO", mime="video/webm",
                        url="https://upload.wikimedia.org/nolabel.webm", width=1080, height=1920, duration=10.0,
                        license_short="", license_url=by_url,
                    ),
                }
            }
        }
        image_payload = {
            "query": {
                "pages": {
                    "1": _commons_page(
                        pageid=1, index=1, title="File:BadUrl.jpg", mediatype="BITMAP", mime="image/jpeg",
                        url="https://upload.wikimedia.org/bad.jpg", thumburl="https://upload.wikimedia.org/thumb/bad.jpg",
                        width=1080, height=1920, license_short="Public domain", license_url=by_url,
                    ),
                    "2": _commons_page(
                        pageid=2, index=2, title="File:NoLabel.jpg", mediatype="BITMAP", mime="image/jpeg",
                        url="https://upload.wikimedia.org/nolabel.jpg", thumburl="https://upload.wikimedia.org/thumb/nolabel.jpg",
                        width=1080, height=1920, license_short="", license_url=by_url,
                    ),
                }
            }
        }
        with patch("app.services.wikimedia.requests.get", return_value=SimpleNamespace(status_code=200, json=lambda: video_payload)):
            self.assertEqual(wikimedia.search_videos("test", 5), [])
        with patch("app.services.wikimedia.requests.get", return_value=SimpleNamespace(status_code=200, json=lambda: image_payload)):
            self.assertEqual(wikimedia.search_images("test", VideoAspect.portrait), [])


    def test_search_videos_filters_mime_license_duration_and_aspect(self):
        payload = {
            "query": {
                "pages": {
                    "2": _commons_page(
                        pageid=2,
                        index=2,
                        title="File:PortraitCoffee.webm",
                        mediatype="VIDEO",
                        mime="video/webm",
                        url="https://upload.wikimedia.org/coffee_portrait.webm",
                        width=1080,
                        height=1920,
                        duration=12.4,
                        license_short="CC0",
                    ),
                    "3": _commons_page(
                        pageid=3,
                        index=3,
                        title="File:TooShort.webm",
                        mediatype="VIDEO",
                        mime="video/webm",
                        url="https://upload.wikimedia.org/short.webm",
                        width=1080,
                        height=1920,
                        duration=2.0,
                        license_short="CC0",
                    ),
                    "4": _commons_page(
                        pageid=4,
                        index=4,
                        title="File:NonCommercial.webm",
                        mediatype="VIDEO",
                        mime="video/webm",
                        url="https://upload.wikimedia.org/nc.webm",
                        width=1080,
                        height=1920,
                        duration=15.0,
                        license_short="CC BY-NC 4.0",
                    ),
                    "5": _commons_page(
                        pageid=5,
                        index=5,
                        title="File:OggClip.ogv",
                        mediatype="VIDEO",
                        mime="video/ogg",
                        url="https://upload.wikimedia.org/clip.ogv",
                        width=1080,
                        height=1920,
                        duration=15.0,
                        license_short="Public domain",
                    ),
                    "6": _commons_page(
                        pageid=6,
                        index=6,
                        title="File:LandscapeClip.webm",
                        mediatype="VIDEO",
                        mime="video/webm",
                        url="https://upload.wikimedia.org/landscape.webm",
                        width=1920,
                        height=1080,
                        duration=20.0,
                        license_short="CC BY 4.0",
                    ),
                    "1": _commons_page(
                        pageid=1,
                        index=1,
                        title="File:FirstRelevant.mp4",
                        mediatype="VIDEO",
                        mime="video/mp4",
                        url="https://upload.wikimedia.org/first.mp4",
                        width=720,
                        height=1280,
                        duration=8.9,
                        license_short="Public domain",
                    ),
                }
            }
        }
        fake_response = SimpleNamespace(status_code=200, json=lambda: payload)
        with patch("app.services.wikimedia.requests.get", return_value=fake_response) as get:
            items = wikimedia.search_videos(
                "coffee",
                minimum_duration=5,
                video_aspect=VideoAspect.portrait,
            )

        self.assertEqual(len(items), 2)
        self.assertEqual([item.url for item in items], [
            "https://upload.wikimedia.org/first.mp4",
            "https://upload.wikimedia.org/coffee_portrait.webm",
        ])
        self.assertEqual(items[0].provider, "wikimedia")
        self.assertEqual(items[0].duration, 8)
        self.assertEqual(items[0].source_info["creator"]["name"], "Commons Author")
        self.assertEqual(
            items[0].source_info["source_page"],
            "https://commons.wikimedia.org/wiki/File:FirstRelevant.mp4",
        )
        self.assertIn("User-Agent", get.call_args.kwargs["headers"])


    def test_wikimedia_image_fallback_preserves_script_order(self):
        # logo has only an image, recording has only a video. The fallback image
        # for "logo" must fill the first script slot, not be appended after video.
        def fake_search_videos(search_term, minimum_duration, video_aspect, **kwargs):
            if search_term == "recording":
                return [MaterialInfo(provider="wikimedia", url="https://commons/rec.webm", duration=2.0,
                                     source_info={"search_term": "recording", "provider": "wikimedia", "asset_id": "v1",
                                                  "license": "CC0", "rendition": {"id": "orig", "width": 1920, "height": 1080, "size_bytes": 999}})]
            return []

        def fake_search_images(search_term, video_aspect, **kwargs):
            if search_term == "logo":
                return [MaterialInfo(provider="wikimedia", url="https://commons/logo.jpg", duration=0,
                                     source_info={"search_term": "logo", "provider": "wikimedia", "asset_id": "i1",
                                                  "license": "CC0", "rendition": {"id": "1920w", "width": 1920, "height": 1080, "size_bytes": 1234}})]
            return []

        with (
            patch("app.services.material.wikimedia.search_videos", side_effect=fake_search_videos),
            patch("app.services.material.wikimedia.search_images", side_effect=fake_search_images),
            patch("app.services.material.wikimedia.download_image", return_value="/tmp/logo.jpg"),
            patch("app.services.material.wikimedia.request_headers", return_value={}),
            patch("app.services.material.save_video", side_effect=lambda *a, **k: "/tmp/recording.mp4"),
            patch("app.services.material.video.render_image_zoom_video", return_value="/tmp/logo_rendered.mp4"),
            patch("app.services.material._get_downloaded_video_duration", return_value=2.0),
            patch("app.services.material.task_artifacts.patch_script_data") as patch_script,
        ):
            paths = material.download_videos(
                task_id="t1",
                search_terms=["logo", "recording"],
                source="wikimedia",
                video_aspect=VideoAspect.portrait,
                audio_duration=4.0,
                max_clip_duration=2,
                match_script_order=True,
            )

        self.assertEqual(paths, ["/tmp/logo_rendered.mp4", "/tmp/recording.mp4"])
        # Source record should preserve license/size_bytes for traceability.
        saved = patch_script.call_args.kwargs.get("material_sources") or []
        self.assertTrue(any(r.get("license") == "CC0" for r in saved))
        self.assertTrue(any((r.get("rendition") or {}).get("size_bytes") == 1234 for r in saved))

    def test_wikimedia_image_fallback_fills_earliest_gap_six_seconds(self):
        # logo has one image and no video; recording has two videos (slot
        # counts start at [0, 2]). With 6s of narration the logo image must
        # fill the earliest gap instead of being skipped entirely.
        def fake_search_videos(search_term, minimum_duration, video_aspect, **kwargs):
            if search_term == "recording":
                return [
                    MaterialInfo(provider="wikimedia", url="https://commons/rec1.webm", duration=2.0,
                                 source_info={"search_term": "recording", "provider": "wikimedia", "asset_id": "v1",
                                              "license": "CC0", "rendition": {"id": "orig", "width": 1920, "height": 1080, "size_bytes": 999}}),
                    MaterialInfo(provider="wikimedia", url="https://commons/rec2.webm", duration=2.0,
                                 source_info={"search_term": "recording", "provider": "wikimedia", "asset_id": "v2",
                                              "license": "CC0", "rendition": {"id": "orig", "width": 1920, "height": 1080, "size_bytes": 888}}),
                ]
            return []

        def fake_search_images(search_term, video_aspect, **kwargs):
            if search_term == "logo":
                return [MaterialInfo(provider="wikimedia", url="https://commons/logo.jpg", duration=0,
                                     source_info={"search_term": "logo", "provider": "wikimedia", "asset_id": "i1",
                                                  "license": "CC0", "rendition": {"id": "1920w", "width": 1920, "height": 1080, "size_bytes": 1234}})]
            return []

        with (
            patch("app.services.material.wikimedia.search_videos", side_effect=fake_search_videos),
            patch("app.services.material.wikimedia.search_images", side_effect=fake_search_images),
            patch("app.services.material.wikimedia.download_image", return_value="/tmp/logo.jpg") as mock_download_image,
            patch("app.services.material.wikimedia.request_headers", return_value={}),
            patch("app.services.material.save_video", side_effect=["/tmp/recording1.mp4", "/tmp/recording2.mp4"]),
            patch("app.services.material.video.render_image_zoom_video", return_value="/tmp/logo_rendered.mp4"),
            patch("app.services.material._get_downloaded_video_duration", return_value=2.0),
            patch("app.services.material.task_artifacts.patch_script_data") as patch_script,
        ):
            paths = material.download_videos(
                task_id="t1",
                search_terms=["logo", "recording"],
                source="wikimedia",
                video_aspect=VideoAspect.portrait,
                audio_duration=6.0,
                max_clip_duration=2,
                match_script_order=True,
            )

        self.assertEqual(paths, ["/tmp/logo_rendered.mp4", "/tmp/recording1.mp4", "/tmp/recording2.mp4"])
        mock_download_image.assert_called_once()
        self.assertEqual(mock_download_image.call_args.args[0], "https://commons/logo.jpg")
        saved = patch_script.call_args.kwargs.get("material_sources") or []
        self.assertEqual([r.get("search_term") for r in saved], ["logo", "recording", "recording"])

    def test_wikimedia_image_fallback_fills_empty_first_slot_when_later_term_covers_duration(self):
        # logo has one image and no video; recording has three videos. With
        # 4s of narration the recording clips alone already cover the
        # duration, but the empty first slot must still get its image first.
        def fake_search_videos(search_term, minimum_duration, video_aspect, **kwargs):
            if search_term == "recording":
                return [
                    MaterialInfo(provider="wikimedia", url=f"https://commons/rec{i}.webm", duration=2.0,
                                 source_info={"search_term": "recording", "provider": "wikimedia", "asset_id": f"v{i}",
                                              "license": "CC0", "rendition": {"id": "orig", "width": 1920, "height": 1080, "size_bytes": 999}})
                    for i in (1, 2, 3)
                ]
            return []

        def fake_search_images(search_term, video_aspect, **kwargs):
            if search_term == "logo":
                return [MaterialInfo(provider="wikimedia", url="https://commons/logo.jpg", duration=0,
                                     source_info={"search_term": "logo", "provider": "wikimedia", "asset_id": "i1",
                                                  "license": "CC0", "rendition": {"id": "1920w", "width": 1920, "height": 1080, "size_bytes": 1234}})]
            return []

        with (
            patch("app.services.material.wikimedia.search_videos", side_effect=fake_search_videos),
            patch("app.services.material.wikimedia.search_images", side_effect=fake_search_images),
            patch("app.services.material.wikimedia.download_image", return_value="/tmp/logo.jpg") as mock_download_image,
            patch("app.services.material.wikimedia.request_headers", return_value={}),
            patch("app.services.material.save_video", side_effect=["/tmp/recording1.mp4", "/tmp/recording2.mp4", "/tmp/recording3.mp4"]),
            patch("app.services.material.video.render_image_zoom_video", return_value="/tmp/logo_rendered.mp4"),
            patch("app.services.material._get_downloaded_video_duration", return_value=2.0),
            patch("app.services.material.task_artifacts.patch_script_data") as patch_script,
        ):
            paths = material.download_videos(
                task_id="t1",
                search_terms=["logo", "recording"],
                source="wikimedia",
                video_aspect=VideoAspect.portrait,
                audio_duration=4.0,
                max_clip_duration=2,
                match_script_order=True,
            )

        self.assertEqual(paths[0], "/tmp/logo_rendered.mp4")
        mock_download_image.assert_called_once()
        self.assertEqual(mock_download_image.call_args.args[0], "https://commons/logo.jpg")
        saved = patch_script.call_args.kwargs.get("material_sources") or []
        self.assertTrue(saved)
        self.assertEqual(saved[0].get("search_term"), "logo")

    def test_search_videos_handles_http_errors_and_bad_json(self):
        for resp in (
            SimpleNamespace(status_code=429, json=lambda: {}),
            SimpleNamespace(status_code=503, json=lambda: {}),
            SimpleNamespace(status_code=200, json=lambda: (_ for _ in ()).throw(ValueError("bad json"))),
        ):
            with (
                patch("app.services.wikimedia.requests.get", return_value=resp),
                patch("app.services.wikimedia.time.sleep"),
            ):
                self.assertEqual(wikimedia.search_videos("ocean", 3), [])

    def test_search_videos_skips_oversized_files(self):
        payload = {
            "query": {
                "pages": {
                    "1": _commons_page(
                        pageid=1,
                        index=1,
                        title="File:HugeClip.webm",
                        mediatype="VIDEO",
                        mime="video/webm",
                        url="https://upload.wikimedia.org/huge.webm",
                        width=1080,
                        height=1920,
                        duration=30.0,
                        license_short="CC0",
                        size=2 * 1024 * 1024 * 1024,
                    ),
                    "2": _commons_page(
                        pageid=2,
                        index=2,
                        title="File:ReasonableClip.mp4",
                        mediatype="VIDEO",
                        mime="video/mp4",
                        url="https://upload.wikimedia.org/reasonable.mp4",
                        width=1080,
                        height=1920,
                        duration=12.0,
                        license_short="CC0",
                        size=100 * 1024 * 1024,
                    ),
                }
            }
        }
        fake_response = SimpleNamespace(status_code=200, json=lambda: payload)
        with patch("app.services.wikimedia.requests.get", return_value=fake_response):
            items = wikimedia.search_videos("apollo 11 nasa", 5)

        self.assertEqual([item.url for item in items], [
            "https://upload.wikimedia.org/reasonable.mp4"
        ])
        self.assertEqual(
            items[0].source_info["rendition"]["size_bytes"], 100 * 1024 * 1024
        )

    def test_query_commons_retries_busy_api_error_and_surfaces_it(self):
        busy = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "error": {
                    "code": "cirrussearch-too-busy-error",
                    "info": "The search backend is too busy",
                }
            },
        )
        ok = SimpleNamespace(
            status_code=200,
            json=lambda: {"query": {"pages": {"1": {"pageid": 1, "index": 1}}}},
        )
        with (
            patch(
                "app.services.wikimedia.requests.get",
                side_effect=[busy, busy, ok],
            ) as get,
            patch("app.services.wikimedia.time.sleep") as sleep,
        ):
            pages = wikimedia._query_commons("ocean", "video")

        self.assertEqual(get.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(len(pages), 1)

        with (
            patch("app.services.wikimedia.requests.get", return_value=busy) as get,
            patch("app.services.wikimedia.time.sleep") as sleep,
            patch("app.services.wikimedia.logger.error") as log_error,
        ):
            pages = wikimedia._query_commons("sunset", "video")

        self.assertEqual(pages, [])
        self.assertEqual(get.call_count, wikimedia.COMMONS_API_MAX_ATTEMPTS)
        self.assertEqual(sleep.call_count, wikimedia.COMMONS_API_MAX_ATTEMPTS - 1)
        self.assertTrue(
            any(
                "cirrussearch-too-busy-error" in str(call.args)
                for call in log_error.call_args_list
            )
        )

    def test_search_images_prefers_matching_aspect_and_filters_unsafe(self):
        payload = {
            "query": {
                "pages": {
                    "1": _commons_page(
                        pageid=1,
                        index=1,
                        title="File:LandscapePhoto.jpg",
                        mediatype="BITMAP",
                        mime="image/jpeg",
                        url="https://upload.wikimedia.org/full_l.jpg",
                        thumburl="https://thumb.wikimedia.org/1920px-l.jpg",
                        width=2400,
                        height=1600,
                        license_short="Public domain",
                    ),
                    "2": _commons_page(
                        pageid=2,
                        index=2,
                        title="File:PortraitPhoto.png",
                        mediatype="BITMAP",
                        mime="image/png",
                        url="https://upload.wikimedia.org/full_p.png",
                        thumburl="https://thumb.wikimedia.org/1920px-p.png",
                        width=1200,
                        height=1800,
                        license_short="CC0",
                    ),
                    "3": _commons_page(
                        pageid=3,
                        index=3,
                        title="File:TooSmall.jpg",
                        mediatype="BITMAP",
                        mime="image/jpeg",
                        url="https://upload.wikimedia.org/tiny.jpg",
                        width=400,
                        height=400,
                        license_short="CC0",
                    ),
                    "4": _commons_page(
                        pageid=4,
                        index=4,
                        title="File:Restricted.jpg",
                        mediatype="BITMAP",
                        mime="image/jpeg",
                        url="https://upload.wikimedia.org/nc.jpg",
                        width=1200,
                        height=1800,
                        license_short="CC BY-NC 4.0",
                    ),
                }
            }
        }
        fake_response = SimpleNamespace(status_code=200, json=lambda: payload)
        with patch("app.services.wikimedia.requests.get", return_value=fake_response):
            items = wikimedia.search_images("coffee", video_aspect=VideoAspect.portrait)

        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].url, "https://thumb.wikimedia.org/1920px-p.png")
        self.assertEqual(items[1].url, "https://thumb.wikimedia.org/1920px-l.jpg")

    def test_download_image_validates_image_bytes(self):
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color=(10, 20, 30)).save(buf, format="JPEG")
        valid_bytes = buf.getvalue()

        class _FakeResp:
            def __init__(self, data: bytes):
                self._data = data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size=65536):
                yield self._data

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch(
                "app.services.wikimedia.requests.get",
                return_value=_FakeResp(valid_bytes),
            ):
                saved = wikimedia.download_image(
                    "https://thumb.wikimedia.org/sample.jpg", tmpdir
                )
            self.assertTrue(saved and Path(saved).exists())

            with patch(
                "app.services.wikimedia.requests.get",
                return_value=_FakeResp(b"not an image"),
            ):
                bad = wikimedia.download_image(
                    "https://thumb.wikimedia.org/corrupt.jpg", tmpdir
                )
            self.assertEqual(bad, "")

    def test_download_videos_wikimedia_passes_headers_and_falls_back_to_images(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            video_item = MaterialInfo(
                provider="wikimedia",
                url="https://upload.wikimedia.org/clip1.webm",
                duration=4,
                source_info={"provider": "wikimedia", "asset_id": "10", "rendition": {"width": 1080, "height": 1920}},
            )
            image_item = MaterialInfo(
                provider="wikimedia",
                url="https://thumb.wikimedia.org/photo1.jpg",
                duration=0,
                source_info={"provider": "wikimedia", "asset_id": "20", "rendition": {"width": 1080, "height": 1920}},
            )
            saved_vid = str(Path(tmpdir) / "vid.mp4")
            saved_img = str(Path(tmpdir) / "img.jpg")
            rendered_img_vid = str(Path(tmpdir) / "zoom.mp4")
            Path(saved_vid).write_bytes(b"v")
            Path(saved_img).write_bytes(b"i")
            Path(rendered_img_vid).write_bytes(b"z")

            with (
                patch("app.services.material._search_videos_with_cache", return_value=[video_item]),
                patch("app.services.material.save_video", return_value=saved_vid) as mock_save_video,
                patch("app.services.material.wikimedia.search_images", return_value=[image_item]),
                patch("app.services.material.wikimedia.download_image", return_value=saved_img),
                patch("app.services.material.video.render_image_zoom_video", return_value=rendered_img_vid) as mock_zoom,
                patch("app.services.material._persist_material_sources") as mock_persist,
                patch("app.services.material.utils.task_dir", return_value=tmpdir),
            ):
                paths = material.download_videos(
                    task_id="task-wiki",
                    search_terms=["ancient astronomy"],
                    video_aspect=VideoAspect.portrait,
                    audio_duration=8.0,
                    max_clip_duration=4,
                    source="wikimedia",
                    image_motion=ImageMotion.zoom,
                )

            self.assertEqual(paths, [saved_vid, rendered_img_vid])
            self.assertEqual(
                mock_save_video.call_args.kwargs["request_headers"],
                wikimedia.request_headers(),
            )
            mock_zoom.assert_called_once_with(
                saved_img, 4, image_motion=ImageMotion.zoom
            )
            persisted = mock_persist.call_args.args[1]
            self.assertEqual(len(persisted), 2)
            self.assertEqual(persisted[0]["provider"], "wikimedia")
            self.assertEqual(persisted[1]["asset_id"], "20")

    def test_download_videos_wikimedia_script_order_image_fallback(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            img_a = MaterialInfo(
                provider="wikimedia",
                url="https://thumb.wikimedia.org/a.jpg",
                duration=0,
                source_info={"provider": "wikimedia", "asset_id": "a", "rendition": {"width": 1080, "height": 1920}},
            )
            img_b = MaterialInfo(
                provider="wikimedia",
                url="https://thumb.wikimedia.org/b.jpg",
                duration=0,
                source_info={"provider": "wikimedia", "asset_id": "b", "rendition": {"width": 1080, "height": 1920}},
            )
            saved_a = str(Path(tmpdir) / "a.jpg")
            saved_b = str(Path(tmpdir) / "b.jpg")
            vid_a = str(Path(tmpdir) / "a.mp4")
            vid_b = str(Path(tmpdir) / "b.mp4")
            for p in (saved_a, saved_b, vid_a, vid_b):
                Path(p).write_bytes(b"x")

            with (
                patch("app.services.material._search_videos_with_cache", return_value=[]),
                patch(
                    "app.services.material.wikimedia.search_images",
                    side_effect=[[img_a], [img_b]],
                ),
                patch(
                    "app.services.material.wikimedia.download_image",
                    side_effect=[saved_a, saved_b],
                ),
                patch(
                    "app.services.material.video.render_image_zoom_video",
                    side_effect=[vid_a, vid_b],
                ),
                patch("app.services.material._persist_material_sources") as mock_persist,
                patch("app.services.material.utils.task_dir", return_value=tmpdir),
            ):
                paths = material.download_videos(
                    task_id="task-wiki-order",
                    search_terms=["term one", "term two"],
                    video_aspect=VideoAspect.portrait,
                    audio_duration=6.0,
                    max_clip_duration=4,
                    source="wikimedia",
                    match_script_order=True,
                )

            self.assertEqual(paths, [vid_a, vid_b])
            persisted = mock_persist.call_args.args[1]
            self.assertEqual([r["asset_id"] for r in persisted], ["a", "b"])

    def test_search_videos_wikimedia_delegates_tls_verify(self):
        with (
            patch("app.services.material._get_tls_verify", return_value=False),
            patch("app.services.material.wikimedia.search_videos", return_value=[]) as mock_search,
        ):
            res = material.search_videos_wikimedia("nebula", 5, VideoAspect.landscape)
        self.assertEqual(res, [])
        mock_search.assert_called_once_with(
            search_term="nebula",
            minimum_duration=5,
            video_aspect=VideoAspect.landscape,
            verify=False,
        )

    def test_search_images_falls_back_to_cc_zero_category_when_primary_hits_lack_pd_cc0(self):
        primary_pages = {
            str(i): _commons_page(
                pageid=i,
                index=i,
                title=f"File:Attr{i}.jpg",
                mediatype="BITMAP",
                mime="image/jpeg",
                url=f"https://upload.wikimedia.org/attr{i}.jpg",
                width=1600,
                height=1200,
                license_short="CC BY-SA 4.0",
            )
            for i in range(1, 6)
        }
        cc0_pages = {
            "99": _commons_page(
                pageid=99,
                index=1,
                title="File:ZeroForest.jpg",
                mediatype="BITMAP",
                mime="image/jpeg",
                url="https://upload.wikimedia.org/zero_forest.jpg",
                thumburl="https://thumb.wikimedia.org/zero_forest.jpg",
                width=1200,
                height=1800,
                license_short="CC0",
            )
        }
        responses = [
            SimpleNamespace(status_code=200, json=lambda: {"query": {"pages": primary_pages}}),
            SimpleNamespace(status_code=200, json=lambda: {"query": {"pages": cc0_pages}}),
        ]
        with patch("app.services.wikimedia.requests.get", side_effect=responses) as get:
            items = wikimedia.search_images("forest", video_aspect=VideoAspect.portrait)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://thumb.wikimedia.org/zero_forest.jpg")
        self.assertEqual(get.call_count, 2)
        self.assertIn("CC-Zero", get.call_args_list[1].args[0])

    def test_non_wikimedia_save_video_omits_request_headers(self):
        item = MaterialInfo(
            provider="pexels",
            url="https://v.example/clip.mp4",
            duration=5,
            source_info={"provider": "pexels", "asset_id": "1", "rendition": {"width": 1080, "height": 1920}},
        )
        calls = []

        def fake_save_video(video_url, save_dir=""):
            calls.append((video_url, save_dir))
            return "/tmp/clip.mp4"

        with (
            patch("app.services.material._search_videos_with_cache", return_value=[item]),
            patch("app.services.material.save_video", side_effect=fake_save_video),
            patch("app.services.material._persist_material_sources"),
        ):
            paths = material.download_videos(
                task_id="task-pexels-2arg",
                search_terms=["city"],
                video_aspect=VideoAspect.portrait,
                audio_duration=4.0,
                max_clip_duration=5,
                source="pexels",
            )
        self.assertEqual(paths, ["/tmp/clip.mp4"])
        self.assertEqual(calls, [("https://v.example/clip.mp4", "")])


if __name__ == "__main__":
    unittest.main()
