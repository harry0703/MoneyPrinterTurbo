import json
from http.client import RemoteDisconnected
from unittest.mock import Mock

import pytest

import cli
from app.services import material
from app.services import pixelrouter_video as provider

KEY = "pr_test_" + "0" * 48
ID = "gen_00000000-0000-0000-0000-000000000001"
BALANCE = dict(frozen=False, available_usd=4)
QUOTE = dict(model="example/model", type="video", cost_usd=0.1)
PENDING = dict(QUOTE, id=ID, status="pending")
DONE = dict(PENDING, status="completed", output="/media/example.mp4")


@pytest.fixture
def settings():
    return provider.video_settings({"pixelrouter_api_key": KEY})


def clip(settings, tmp_path):
    return provider.generate_video(
        search_term="lake", video_aspect="16:9", output_dir=tmp_path, settings=settings
    )


def test_video_receipt(monkeypatch, settings, tmp_path):
    api = Mock(side_effect=[QUOTE, QUOTE, BALANCE, DONE])
    download = Mock(return_value=(tmp_path / "video.mp4", 4.9, 854, 480))
    monkeypatch.setattr(provider, "request", api)
    monkeypatch.setattr(provider, "download_content", download)
    output = clip(settings, tmp_path)
    assert output.duration == 4.9
    assert output.source_info["asset_id"] == ID
    assert output.source_info["rendition"]["id"] == QUOTE["model"]
    assert api.call_args.args[2]["max_cost"] == 0.1
    assert api.call_args.args[3]
    assert download.call_args.kwargs["headers"] == {}
    assert KEY not in repr(output)
    assert KEY not in repr(settings)


@pytest.mark.parametrize(
    "rows,receipt",
    [
        ([dict(QUOTE, cost_usd=3)], ""),
        ([QUOTE, QUOTE, BALANCE, TimeoutError(KEY)], ""),
        ([QUOTE, QUOTE, BALANCE, PENDING, TimeoutError(KEY)], ID),
        ([QUOTE, QUOTE, BALANCE, dict(PENDING, status="failed")], ID),
        ([QUOTE, QUOTE, BALANCE, DONE], ID),
    ],
)
def test_failure_stops_submission(monkeypatch, tmp_path, settings, rows, receipt):
    api = Mock(side_effect=rows)
    monkeypatch.setattr(provider, "request", api)
    monkeypatch.setattr(provider, "download_content", Mock(side_effect=ValueError(KEY)))
    with pytest.raises(provider.PixelRouterVideoError) as exc:
        clip(settings, tmp_path)
    assert exc.value.task_id == receipt
    assert KEY not in str(exc.value)
    assert sum(c.args[1] == "generations" for c in api.call_args_list) == (0 if len(rows) == 1 else 1)


def _render(monkeypatch, tmp_path, settings, *answers):
    """Run one clip over a fake connection and return the methods and paths that were sent."""
    sent = []
    rows = iter([QUOTE, QUOTE, BALANCE, *answers])

    class Connection:
        def __init__(self, host, timeout):
            pass

        def request(self, method, path, body, headers):
            sent.append((method, path.removeprefix("/v1/")))

        def getresponse(self):
            row = next(rows)
            if isinstance(row, Exception):
                raise row
            if isinstance(row, dict):
                row = json.dumps(dict(row, sandbox=True)).encode()
            return Mock(status=row if isinstance(row, int) else 200, read=lambda _: row)

        def close(self):
            pass

    monkeypatch.setattr(provider, "HTTPSConnection", Connection)
    monkeypatch.setitem(provider.generate.__kwdefaults__, "pause", lambda _: None)
    monkeypatch.setattr(
        provider, "download_content", Mock(return_value=(tmp_path / "video.mp4", 4.9, 854, 480))
    )
    try:
        return clip(settings, tmp_path), sent[3:]
    except provider.PixelRouterVideoError as exc:
        return exc, sent[3:]


SUBMIT = ("POST", "generations")
CHECK = ("GET", "generations/" + ID)


@pytest.mark.parametrize(
    "answers",
    [
        [503],
        [408, 429],
        [b'{"id"'],
        [RemoteDisconnected()],
        [TimeoutError()],
        [502] * 5,
        [502] * 5 + [PENDING] + [502] * 5,
    ],
)
def test_temporary_status_errors_keep_the_paid_clip(monkeypatch, tmp_path, settings, answers):
    output, sent = _render(monkeypatch, tmp_path, settings, PENDING, *answers, DONE)
    assert not isinstance(output, Exception), output
    assert output.source_info["asset_id"] == ID
    assert sent == [SUBMIT] + [CHECK] * (len(answers) + 1)


@pytest.mark.parametrize("status,checks", [(503, 6), (401, 1), (404, 1)])
def test_lasting_status_errors_stop_and_keep_the_job_id(monkeypatch, tmp_path, settings, status, checks):
    error, sent = _render(monkeypatch, tmp_path, settings, PENDING, *[status] * 10)
    assert isinstance(error, provider.PixelRouterVideoError)
    assert error.task_id == ID
    assert sent == [SUBMIT] + [CHECK] * checks


@pytest.mark.parametrize("answer", [503, TimeoutError()])
def test_unanswered_submission_is_not_repeated(monkeypatch, tmp_path, settings, answer):
    error, sent = _render(monkeypatch, tmp_path, settings, answer, PENDING, DONE)
    assert isinstance(error, provider.PixelRouterVideoError)
    assert sent == [SUBMIT]


def test_stop_when_narration_is_covered(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    api = Mock(side_effect=[QUOTE, QUOTE, BALANCE, DONE, QUOTE, QUOTE, BALANCE, dict(DONE, id=ID[:-1] + "2")])
    monkeypatch.setattr(provider, "request", api)
    monkeypatch.setattr(
        provider, "download_content", lambda _, task_id, **kw: (tmp_path / (task_id + ".mp4"), 5, 854, 480)
    )
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))
    paths = material.download_videos(
        task_id="job",
        search_terms=["lake", "boat", "unused"],
        source="pixelrouter",
        audio_duration=7.0,
        max_clip_duration=5,
    )
    assert len(paths) == 2
    assert [c.args[2]["prompt"] for c in api.call_args_list if c.args[1] == "generations"] == ["lake", "boat"]


def test_invalid_later_prompt_fails_before_any_paid_job(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    request = Mock()
    monkeypatch.setattr(provider, "request", request)
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    with pytest.raises(provider.PixelRouterVideoError, match="prompt"):
        material.download_videos(
            task_id="job",
            search_terms=["paper boat", "x" * 2001],
            source="pixelrouter",
            audio_duration=7.0,
            max_clip_duration=5,
        )
    request.assert_not_called()


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "pixelrouter"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-pixelrouter-charge"]).confirm_pixelrouter_charge
