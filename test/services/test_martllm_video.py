import itertools
import math
from unittest.mock import Mock

import pytest
import requests

import cli
from app.services import material
from app.services import martllm_video as provider

KEY = "mart_" + "0" * 40
ID = "00000000-0000-4000-8000-000000000001"
MODEL = "pixverse/pixverse-v6"
QUOTE = dict(object="quote", valid=True, model=MODEL, cost_usd=0.17, max_cost_usd=0.17)
BALANCE = dict(balance_usd=4, held_usd=0, available_usd=4)
QUEUED = dict(id=ID, status="queued", model=MODEL)
DONE = dict(QUEUED, status="succeeded", results=[dict(artifact_index=0, url="/v1/media/artifacts/x/0")])


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(provider.time, "sleep", lambda _: None)


@pytest.fixture
def settings():
    return provider.video_settings({"martllm_api_key": KEY})


def clip(settings, tmp_path):
    return provider.generate_video(
        search_term="lake", video_aspect="9:16", output_dir=tmp_path, settings=settings
    )


def submissions(api):
    return [c for c in api.call_args_list if c.args[1] == "video/generations" and len(c.args) > 3]


def test_video_settings_defaults_and_validation(monkeypatch):
    monkeypatch.delenv("MARTLLM_API_KEY", raising=False)
    settings = provider.video_settings({"martllm_api_key": KEY})
    assert (settings.model, settings.max_usd) == (provider.DEFAULT_MODEL, provider.DEFAULT_MAX_USD)
    assert KEY not in repr(settings)
    for values in ({}, {"martllm_api_key": "sk-other"}, {"martllm_api_key": "mart_ bad"}):
        with pytest.raises(provider.MartLLMVideoError, match="API key"):
            provider.video_settings(values)
    with pytest.raises(provider.MartLLMVideoError, match="model"):
        provider.video_settings({"martllm_api_key": KEY, "martllm_video_model": "example/unknown"})
    for limit in (0, -1, "abc", True, math.nan, math.inf):
        with pytest.raises(provider.MartLLMVideoError, match="limit"):
            provider.video_settings({"martllm_api_key": KEY, "martllm_video_max_usd": limit})
    monkeypatch.setenv("MARTLLM_API_KEY", "ull_" + "1" * 32)
    assert provider.video_settings({"martllm_video_max_usd": "0.5"}).max_usd == 0.5


def test_signature_binds_key_model_and_limit():
    base = provider.video_settings({"martllm_api_key": KEY})
    other = [
        {"martllm_api_key": KEY[:-1] + "1"},
        {"martllm_api_key": KEY, "martllm_video_model": MODEL},
        {"martllm_api_key": KEY, "martllm_video_max_usd": 2},
    ]
    signatures = {provider.video_settings(values).charge_signature() for values in other}
    assert base.charge_signature() not in signatures and len(signatures) == 3


def test_video_receipt(monkeypatch, settings, tmp_path):
    api = Mock(side_effect=[QUOTE, BALANCE, QUEUED, DONE])
    download = Mock(return_value=(tmp_path / "video.mp4", 5.0, 720, 1280))
    monkeypatch.setattr(provider, "request", api)
    monkeypatch.setattr(provider, "download_content", download)
    output = clip(settings, tmp_path)
    quote = api.call_args_list[0].args[2]
    assert quote["validate"] is True and quote["model"] == provider.DEFAULT_MODEL
    assert api.call_args_list[1].args[1] == "balance"
    [submit] = submissions(api)
    assert "validate" not in submit.args[2]
    assert submit.args[2]["model"] == MODEL
    assert submit.args[2]["max_cost"] == settings.max_usd
    assert submit.args[2]["aspect_ratio"] == "9:16"
    assert submit.args[2]["duration_seconds"] == 5
    assert submit.args[3]
    assert api.call_args_list[3].args[1] == "video/generations/" + ID
    assert download.call_args.kwargs["url"] == f"https://api.martllm.com/v1/media/artifacts/{ID}/0"
    assert download.call_args.kwargs["headers"]["Authorization"] == "Bearer " + KEY
    assert output.duration == 5.0
    assert output.source_info["asset_id"] == ID
    assert output.source_info["rendition"]["id"] == MODEL
    assert KEY not in repr(output)


@pytest.mark.parametrize(
    "rows,receipt,submitted",
    [
        ([dict(QUOTE, cost_usd=3, max_cost_usd=3)], "", 0),
        ([dict(QUOTE, valid=False)], "", 0),
        ([QUOTE, dict(BALANCE, available_usd=0.01)], "", 0),
        ([QUOTE, BALANCE, TimeoutError(KEY)], "", 1),
        ([QUOTE, BALANCE, dict(QUEUED, id="not-a-job")], "", 1),
        ([QUOTE, BALANCE, QUEUED, TimeoutError(KEY)], ID, 1),
        ([QUOTE, BALANCE, dict(QUEUED, status="failed")], ID, 1),
        ([QUOTE, BALANCE, dict(QUEUED, status="expired")], ID, 1),
        ([QUOTE, BALANCE, dict(QUEUED, status="paused")], ID, 1),
        ([QUOTE, BALANCE, dict(DONE, results=[])], ID, 1),
        ([QUOTE, BALANCE, DONE], ID, 1),
    ],
)
def test_failure_never_resubmits(monkeypatch, tmp_path, settings, rows, receipt, submitted):
    api = Mock(side_effect=rows)
    monkeypatch.setattr(provider, "request", api)
    monkeypatch.setattr(provider, "download_content", Mock(side_effect=ValueError(KEY)))
    with pytest.raises(provider.MartLLMVideoError) as exc:
        clip(settings, tmp_path)
    assert exc.value.task_id == receipt
    assert KEY not in str(exc.value)
    assert len(submissions(api)) == submitted


def test_fixed_model_must_not_change_at_quote(monkeypatch, tmp_path):
    settings = provider.video_settings({"martllm_api_key": KEY, "martllm_video_model": MODEL})
    api = Mock(side_effect=[dict(QUOTE, model="example/other")])
    monkeypatch.setattr(provider, "request", api)
    with pytest.raises(provider.MartLLMVideoError):
        clip(settings, tmp_path)
    assert submissions(api) == []


def test_poll_deadline_stops_without_resubmitting(monkeypatch, tmp_path, settings):
    clock = itertools.chain([0], itertools.repeat(provider.RUN_TIMEOUT + 1))
    monkeypatch.setattr(provider.time, "monotonic", lambda: next(clock))
    api = Mock(side_effect=[QUOTE, BALANCE, QUEUED])
    monkeypatch.setattr(provider, "request", api)
    with pytest.raises(provider.MartLLMVideoError) as exc:
        clip(settings, tmp_path)
    assert exc.value.task_id == ID
    assert len(submissions(api)) == 1


class _Response:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.content = b"{}"

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _session(response, calls):
    class Session:
        trust_env = True

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def request(self, method, url, **kwargs):
            calls.append((method, url, kwargs, self.trust_env))
            return response

    return Session


def test_request_sends_key_only_to_api_and_hides_it_in_errors(monkeypatch):
    calls = []
    monkeypatch.setattr(provider.requests, "Session", _session(_Response(202, dict(QUEUED)), calls))
    assert provider.request(KEY, "video/generations", {"model": MODEL}, "token-1")["id"] == ID
    method, url, kwargs, trust_env = calls[0]
    assert (method, url) == ("POST", "https://api.martllm.com/v1/video/generations")
    assert kwargs["headers"]["Authorization"] == "Bearer " + KEY
    assert kwargs["headers"]["Idempotency-Key"] == "token-1"
    assert kwargs["allow_redirects"] is False and trust_env is False

    error = {"error": {"code": "insufficient_balance", "message": "echo " + KEY}}
    monkeypatch.setattr(provider.requests, "Session", _session(_Response(402, error), []))
    with pytest.raises(RuntimeError) as exc:
        provider.request(KEY, "balance")
    assert "HTTP 402 insufficient_balance" in str(exc.value)
    assert KEY not in str(exc.value)

    odd = {"error": {"code": "bad " + KEY}}
    monkeypatch.setattr(provider.requests, "Session", _session(_Response(400, odd), []))
    with pytest.raises(RuntimeError) as exc:
        provider.request(KEY, "balance")
    assert KEY not in str(exc.value)

    monkeypatch.setattr(provider.requests, "Session", _session(_Response(200, ValueError(KEY)), []))
    with pytest.raises(RuntimeError, match="unavailable") as exc:
        provider.request(KEY, "balance")
    assert KEY not in str(exc.value)


def _render(monkeypatch, tmp_path, settings, *answers):
    """Run one clip over a fake transport and return the methods and paths that were sent."""
    sent = []
    rows = iter([QUOTE, BALANCE, *answers])

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def request(self, method, url, **kwargs):
            sent.append((method, url.removeprefix(provider.API_BASE + "/")))
            row = next(rows)
            if isinstance(row, Exception):
                raise row
            return _Response(row, {}) if isinstance(row, int) else _Response(200, row)

    monkeypatch.setattr(provider.requests, "Session", Session)
    monkeypatch.setattr(
        provider, "download_content", Mock(return_value=(tmp_path / "video.mp4", 5.0, 720, 1280))
    )
    try:
        return clip(settings, tmp_path), sent[2:]
    except provider.MartLLMVideoError as exc:
        return exc, sent[2:]


SUBMIT = ("POST", "video/generations")
CHECK = ("GET", "video/generations/" + ID)


@pytest.mark.parametrize(
    "answers",
    [
        [503],
        [408, 429],
        [[]],
        [requests.ConnectionError()],
        [requests.Timeout()],
        [502] * 5,
        [502] * 5 + [QUEUED] + [502] * 5,
    ],
)
def test_temporary_status_errors_keep_the_paid_clip(monkeypatch, tmp_path, settings, answers):
    output, sent = _render(monkeypatch, tmp_path, settings, QUEUED, *answers, DONE)
    assert not isinstance(output, Exception), output
    assert output.source_info["asset_id"] == ID
    assert sent == [SUBMIT] + [CHECK] * (len(answers) + 1)


@pytest.mark.parametrize("status,checks", [(503, 6), (401, 1), (404, 1)])
def test_lasting_status_errors_stop_and_keep_the_job_id(monkeypatch, tmp_path, settings, status, checks):
    error, sent = _render(monkeypatch, tmp_path, settings, QUEUED, *[status] * 10)
    assert isinstance(error, provider.MartLLMVideoError)
    assert error.task_id == ID
    assert f"HTTP {status}" in str(error)
    assert sent == [SUBMIT] + [CHECK] * checks


@pytest.mark.parametrize("answer", [503, requests.Timeout()])
def test_unanswered_submission_is_not_repeated(monkeypatch, tmp_path, settings, answer):
    error, sent = _render(monkeypatch, tmp_path, settings, answer, QUEUED, DONE)
    assert isinstance(error, provider.MartLLMVideoError)
    assert sent == [SUBMIT]


def test_stop_when_narration_is_covered(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    second = dict(DONE, id=ID[:-1] + "2")
    api = Mock(side_effect=[QUOTE, BALANCE, DONE, QUOTE, BALANCE, second])
    monkeypatch.setattr(provider, "request", api)
    monkeypatch.setattr(
        provider, "download_content", lambda _, task_id, **kw: (tmp_path / (task_id + ".mp4"), 5, 720, 1280)
    )
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))
    paths = material.download_videos(
        task_id="job",
        search_terms=["lake", "boat", "unused"],
        source="martllm",
        audio_duration=7.0,
        max_clip_duration=5,
    )
    assert len(paths) == 2
    assert [c.args[2]["prompt"] for c in submissions(api)] == ["lake", "boat"]


def test_invalid_later_prompt_fails_before_any_paid_job(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    request = Mock()
    monkeypatch.setattr(provider, "request", request)
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))
    with pytest.raises(provider.MartLLMVideoError, match="prompt"):
        material.download_videos(
            task_id="job",
            search_terms=["paper boat", "x" * 2001],
            source="martllm",
            audio_duration=7.0,
            max_clip_duration=5,
        )
    request.assert_not_called()


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "martllm"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-martllm-charge"]).confirm_martllm_charge
