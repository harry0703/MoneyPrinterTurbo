"""Offline contracts for material provider identity and dispatch."""

from unittest.mock import patch

import pytest

from app.providers.material import coverr, pexels, pixabay
from app.providers.material.registry import (
    CLI_VIDEO_SOURCES,
    MATERIAL_DOWNLOAD_SOURCES,
    MATERIAL_PROVIDER_REGISTRY,
    MATERIAL_PROVIDERS,
    SUPPORTED_VIDEO_SOURCES,
    VIDEO_SOURCE_GROUPS,
    material_provider_labels,
)
from app.services import material


def test_registry_preserves_existing_sources_and_ui_order():
    assert VIDEO_SOURCE_GROUPS == {
        "stock_video": ("pexels", "pixabay", "coverr", "aigei"),
        "ai_video": (
            "metaso_minimax", "ofox", "loomloom", "volcengine_seedance",
            "modelflare", "hiapi", "jalapeno", "hotapi", "infistar", "wavespeed", "muapi", "useapi", "yir",
            "pixelrouter", "martllm", "imagineart", "loopling", "beatapi", "studiorouter", "apimodels",
        ),
        "ai_image": ("openai_image", "codex_image", "useapi_image", "clipcloud_image"),
        "local": ("local",),
    }
    assert len(MATERIAL_PROVIDER_REGISTRY) == len(MATERIAL_PROVIDERS) == 29
    assert SUPPORTED_VIDEO_SOURCES == set(MATERIAL_PROVIDERS)
    assert set(CLI_VIDEO_SOURCES) == SUPPORTED_VIDEO_SOURCES - {"loomloom"}
    start = CLI_VIDEO_SOURCES.index("volcengine_seedance")
    assert CLI_VIDEO_SOURCES[start:start + 7] == (
        "volcengine_seedance", "infistar", "modelflare", "hiapi", "jalapeno", "hotapi", "wavespeed",
    )
    assert MATERIAL_DOWNLOAD_SOURCES == SUPPORTED_VIDEO_SOURCES - {"local", "loomloom"}
    labels = material_provider_labels(lambda _: "")
    assert set(labels) == SUPPORTED_VIDEO_SOURCES
    assert len(set(labels.values())) == len(labels)
    # 任务进度只有服务商 ID，不能把所有历史任务都显示为 MiniMax H3。
    assert labels["jalapeno"] == "Jalapeno Cloud"
    assert labels["useapi"] == "useapi.net AI Video"
    assert labels["useapi_image"] == "useapi.net AI Image"
    assert labels["openai_image"] == "OpenAI-compatible Image API"
    assert labels["codex_image"] == "OpenAI Codex Images"


@pytest.mark.parametrize("source", ["unknown-provider", "", None, "local", "loomloom"])
def test_downloader_never_falls_back_to_stock_for_unsupported_source(source):
    with (
        patch.object(pexels, "search_videos_pexels") as pexels_search,
        patch.object(pixabay, "search_videos_pixabay") as pixabay_search,
        patch.object(coverr, "search_videos_coverr") as coverr_search,
    ):
        with pytest.raises(ValueError, match="unsupported material download source"):
            material.download_videos("fixture", ["coffee"], source=source)
    pexels_search.assert_not_called()
    pixabay_search.assert_not_called()
    coverr_search.assert_not_called()


# Expected routes are a test contract, not a second production registry.
DOWNLOAD_HANDLERS = {
    "pexels": "_download_videos_by_script_order",
    "pixabay": "_download_videos_by_script_order",
    "coverr": "_download_videos_by_script_order",
    "aigei": "_download_videos_by_script_order",
    "wavespeed": "_download_videos_wavespeed_on_demand",
    "ofox": "_download_videos_ofox_on_demand",
    "muapi": "_download_videos_muapi_on_demand",
    "useapi": "_download_videos_useapi_on_demand",
    "metaso_minimax": "_download_videos_metaso_minimax_on_demand",
    "volcengine_seedance": "_download_videos_seedance_on_demand",
    "jalapeno": "_download_videos_seedance_on_demand",
    "infistar": "_download_paid_content_on_demand",
    "modelflare": "_download_paid_content_on_demand",
    "hiapi": "_download_paid_content_on_demand",
    "hotapi": "_download_paid_content_on_demand",
    "yir": "_download_paid_content_on_demand",
    "pixelrouter": "_download_paid_content_on_demand",
    "martllm": "_download_paid_content_on_demand",
    "imagineart": "_download_paid_content_on_demand",
    "loopling": "_download_paid_content_on_demand",
    "beatapi": "_download_paid_content_on_demand",
    "studiorouter": "_download_paid_content_on_demand",
    "apimodels": "_download_paid_content_on_demand",
    "openai_image": "_download_videos_openai_image_on_demand",
    "codex_image": "_download_videos_openai_image_on_demand",
    "useapi_image": "_download_videos_openai_image_on_demand",
    "clipcloud_image": "_download_videos_openai_image_on_demand",
}


def test_download_dispatch_cases_cover_every_registered_download_source():
    assert set(DOWNLOAD_HANDLERS) == MATERIAL_DOWNLOAD_SOURCES


@pytest.mark.parametrize("source", sorted(MATERIAL_DOWNLOAD_SOURCES))
def test_registered_material_source_dispatches_only_to_its_handler(source):
    from contextlib import ExitStack
    from types import SimpleNamespace
    from app.models.schema import VideoAspect

    with ExitStack() as stack:
        handlers = {
            name: stack.enter_context(patch.object(material, name, return_value=["generated.mp4"]))
            for name in set(DOWNLOAD_HANDLERS.values())
        }
        stack.enter_context(patch.dict(material.config.app, {
            "material_directory": "", "aigei_api_key": "fixture-key", "hotapi_video_api_key": "fixture-key",
        }))
        stack.enter_context(patch.object(material.hiapi_video, "video_settings", return_value=SimpleNamespace(model="fixture")))
        stack.enter_context(patch.object(material.hiapi_video, "prepare_prompt", side_effect=lambda model, term: term))
        stack.enter_context(patch.object(material.modelflare_video, "video_settings", return_value=object()))
        stack.enter_context(patch.object(material.yir_video, "video_settings", return_value=object()))
        stack.enter_context(patch.object(material.pixelrouter_video, "video_settings", return_value=object()))
        stack.enter_context(patch.object(material.martllm_video, "video_settings", return_value=object()))
        stack.enter_context(patch.object(material.imagineart_video, "video_settings", return_value=object()))
        stack.enter_context(patch.object(material.image, "log_clipcloud_price"))
        stack.enter_context(patch.object(material.loopling_video, "video_settings", return_value=object()))
        stack.enter_context(patch.object(material.beatapi_video, "video_settings", return_value=SimpleNamespace(model="fixture")))
        stack.enter_context(patch.object(material.beatapi_video, "prepare_prompt", side_effect=lambda model, term: term))
        stack.enter_context(patch.object(material.studiorouter_video, "video_settings", return_value=object()))
        stack.enter_context(patch.object(material.apimodels_video, "video_settings", return_value=object()))
        result = material.download_videos(
            "fixture", ["coffee"], source=source, audio_duration=5,
            video_aspect=VideoAspect.landscape, match_script_order=True,
            clip_speed=0.75,
        )
    assert result == ["generated.mp4"]
    handler = handlers[DOWNLOAD_HANDLERS[source]]
    handler.assert_called_once()
    assert sum(mock.call_count for mock in handlers.values()) == 1
    assert handler.call_args.kwargs["audio_duration"] == 5
    assert handler.call_args.kwargs["clip_speed"] == 0.75
    assert handler.call_args.kwargs["search_terms"] == ["coffee"]
    if source in {"volcengine_seedance", "jalapeno"}:
        assert handler.call_args.kwargs["source"] == source
    if source in {"codex_image", "useapi_image", "clipcloud_image"}:
        assert handler.call_args.kwargs["provider"] == source
        assert handler.call_args.kwargs["image_generator"] is getattr(
            material.image, "generate_images_" + source.removesuffix("_image")
        )
    if source in {"infistar", "modelflare", "hiapi", "yir", "pixelrouter", "martllm", "imagineart", "loopling", "beatapi", "studiorouter", "apimodels"}:
        module = getattr(material, source + "_video")
        generator = handler.call_args.kwargs["generate_video"]
        assert getattr(generator, "func", generator) is module.generate_video


@pytest.mark.parametrize("source", ["wavespeed", "openai_image", "infistar"])
@pytest.mark.parametrize("source_seconds,audio_seconds,speed,expected_orders", [
    (4, 6, 0.5, 1),
    (4, 6, 2.0, 3),
    (2, 8, 1.5, 6),
    (2, 8.001, 1.5, 7),
])
def test_paid_material_stops_when_playback_covers_narration(
    source, source_seconds, audio_seconds, speed, expected_orders, tmp_path,
):
    from contextlib import ExitStack
    from app.models.schema import MaterialInfo

    item = MaterialInfo(provider=source, url="fixture.mp4", duration=source_seconds)
    with ExitStack() as stack:
        stack.enter_context(patch.object(material, "_persist_material_sources"))
        stack.enter_context(patch.dict(material.config.app, {"material_directory": str(tmp_path)}))
        if source == "wavespeed":
            generate = stack.enter_context(patch.object(material.wavespeed, "generate_videos_wavespeed", return_value=[item]))
            stack.enter_context(patch.object(material, "_save_generated_video_with_retry", return_value=item.url))
        elif source == "openai_image":
            generate = stack.enter_context(patch.object(material.image, "generate_images_openai", return_value=[item]))
            stack.enter_context(patch.object(material, "_render_openai_image_video", return_value=item.url))
        else:
            generate = stack.enter_context(patch.object(material.infistar_video, "generate_video", return_value=item))
            stack.enter_context(patch.object(material.utils, "task_dir", return_value=str(tmp_path)))
        result = material.download_videos(
            "playback-coverage", [f"shot {index}" for index in range(8)], source=source,
            audio_duration=audio_seconds, max_clip_duration=8, clip_speed=speed,
        )

    assert generate.call_count == expected_orders
    assert result == [item.url] * expected_orders


@pytest.mark.parametrize("provider", ["openai_image", "codex_image", "useapi_image"])
@pytest.mark.parametrize("duration", [float("nan"), float("inf"), -float("inf"), 0])
def test_invalid_image_audio_duration_never_submits_a_paid_request(provider, duration, tmp_path):
    from app.models.schema import VideoAspect

    with (
        patch.object(material, "_persist_material_sources"),
        patch.object(material.codex_image, "capture_context") as capture,
        patch.object(material.image, "generate_images_openai") as generate,
        patch.object(material.image, "generate_images_codex") as codex,
        patch.object(material.image, "generate_images_useapi") as useapi,
        patch.dict(material.config.app, {"material_directory": str(tmp_path)}),
    ):
        assert material.download_videos(
            "fixture", ["first", "second"], source=provider,
            video_aspect=VideoAspect.portrait, audio_duration=duration,
        ) == []
    capture.assert_not_called()
    generate.assert_not_called()
    codex.assert_not_called()
    useapi.assert_not_called()


@pytest.mark.parametrize("provider", ["openai_image", "codex_image", "useapi_image"])
@pytest.mark.parametrize("clip_duration", [0, -1, float("nan"), float("inf")])
def test_invalid_image_clip_duration_is_rejected_before_submission(provider, clip_duration, tmp_path):
    with (
        patch.object(material.codex_image, "capture_context") as capture,
        patch.object(material.image, "generate_images_openai") as generate,
        patch.object(material.image, "generate_images_codex") as codex,
        patch.object(material.image, "generate_images_useapi") as useapi,
        patch.dict(material.config.app, {"material_directory": str(tmp_path)}),
    ):
        with pytest.raises(ValueError, match="image clip duration"):
            material.download_videos(
                "fixture", ["coffee"], source=provider,
                audio_duration=5, max_clip_duration=clip_duration,
            )
    capture.assert_not_called()
    generate.assert_not_called()
    codex.assert_not_called()
    useapi.assert_not_called()


@pytest.mark.parametrize("value, expected", [
    (" key-a ", ("key-a",)),
    (" key-a, ,key-b ", ("key-a", "key-b")),
    (["key-a", None, 3, " ", " key-b "], ("key-a", "key-b")),
    ({"key": "secret"}, ()),
    (True, ()),
    ([], ()),
    (" , ", ()),
])
def test_material_key_normalization_matches_readiness(value, expected):
    from app.providers.material import common
    from webui.settings import provider_readiness

    assert common.normalize_api_keys(value) == expected
    configured = provider_readiness.configured_material_providers(
        {"pexels_api_keys": value}, {"stock_video": ("pexels",)}
    )
    assert ("pexels" in configured["stock_video"]) == bool(expected)
    with patch.dict(common.config.app, {"pexels_api_keys": value}):
        if expected:
            assert common.get_api_key("pexels_api_keys") in expected
        else:
            with pytest.raises(ValueError, match="pexels_api_keys"):
                common.get_api_key("pexels_api_keys")


def test_key_rotation_skips_invalid_entries():
    from app.providers.material import common

    with (
        patch.dict(common.config.app, {"pexels_api_keys": ["a", None, " ", "b"]}),
        patch.object(common, "_api_key_counter", 0),
    ):
        assert [common.get_api_key("pexels_api_keys") for _ in range(4)] == [
            "b", "a", "b", "a"
        ]


@pytest.mark.parametrize("duration", [float("nan"), float("inf"), 0, -1])
def test_invalid_paid_result_duration_stops_before_next_order(duration):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from app.models.schema import VideoAspect

    generated = Mock(return_value=SimpleNamespace(
        url="first.mp4", duration=duration, source_info={"asset_id": "remote-fixture"}
    ))
    with (
        patch.object(material, "_material_source_record", return_value={"asset_id": "fixture"}),
        patch.object(material, "_persist_material_sources") as persist,
        patch.object(material.utils, "task_dir", return_value="fixture"),
        pytest.raises(material.hiapi_video.HiAPIVideoError, match="invalid duration") as error,
    ):
        material._download_paid_content_on_demand(
            task_id="fixture", search_terms=["first", "second"],
            video_aspect=VideoAspect.portrait, audio_duration=10,
            max_clip_duration=5, generate_video=generated,
            error_type=material.hiapi_video.HiAPIVideoError, label="fixture",
        )
    generated.assert_called_once()
    assert error.value.task_id == "remote-fixture"
    persist.assert_called_once_with("fixture", [])
