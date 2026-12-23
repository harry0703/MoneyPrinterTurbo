"""Offline CLI coverage. No model, browser, or video render is needed."""

import json
from unittest.mock import Mock, patch

import pytest

import cli
from app.services.state import MemoryState

ARGS = ["--tensorust-jobs", "C++ & data", "Boston", "--stop-at", "script"]


def sample():
    observed = "2026-01-10T08:00:00.000Z"
    return {
        "items": [
            {
                "title": "Engineer",
                "employer": "Example",
                "location": "Boston",
                "id": "linkedin:123",
                "sample_id": "snapshot",
                "observed_at": observed,
                "salary": None,
            }
        ],
        "sample_status": {
            "product": "linkedin-jobs",
            "id": "snapshot",
            "observed_at": observed,
            "cap_reached": True,
            "item_count": 1,
        },
    }


@pytest.mark.parametrize("language, phrase", [("en", "public LinkedIn"), ("zh-CN", "领英")])
def test_job_script_stage_without_llm(language, phrase, capsys):
    response = Mock(status_code=200)
    response.json.return_value = sample()
    with (
        patch("requests.Session.get", return_value=response) as get,
        patch("app.services.state.state", MemoryState()),
        patch("app.services.llm.generate_script") as llm,
        patch("app.services.task.generate_terms") as terms,
    ):
        assert cli.run_cli(ARGS + ["--video-language", language]) == 0
        llm.assert_not_called()
        terms.assert_not_called()
    get.assert_called_once_with(
        "https://tools.tensorust.com/research-feeds/linkedin-jobs",
        params={"keywords": "C++ & data", "location": "Boston", "format": "json", "channel": "moneyprinter"},
        allow_redirects=False,
        timeout=30,
    )
    result = json.loads(capsys.readouterr().out)["result"]
    assert phrase in result["script"]
    assert "Example" in result["script"] and "2026-01-10" in result["script"]
    assert "None" not in result["script"] and "https://" not in result["script"]
    assert result["job_sample"]["sources"] == ["https://www.linkedin.com/jobs/view/123/"]
    assert "keywords=C%2B%2B+%26+data" in result["job_sample"]["report_url"]


@pytest.mark.parametrize("failure", ["unavailable", "empty", "mismatched", "bad_id", "bad_count"])
def test_invalid_sample_does_not_start_task(failure):
    data = sample()
    if failure == "empty":
        data["items"] = []
        data["sample_status"]["item_count"] = 0
    if failure == "mismatched":
        data["items"][0]["sample_id"] = "other"
    if failure == "bad_id":
        data["items"][0]["id"] = "123"
    if failure == "bad_count":
        data["sample_status"]["item_count"] = True
    response = Mock(status_code=503 if failure == "unavailable" else 200)
    response.json.return_value = data
    with patch("requests.Session.get", return_value=response) as get, patch("app.services.task.start") as start:
        assert cli.run_cli(ARGS) == 1
        get.assert_called_once()
        start.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        ARGS[:3],
        ARGS + ["--batch-file", "tasks.json"],
        ARGS + ["--video-script", "local"],
        ARGS + ["--video-subject", "private"],
        ARGS + ["--video-script-prompt", "private"],
        ARGS + ["--video-language", "fr"],
        ["--tensorust-jobs", "developer", " ", "--stop-at", "script"],
    ],
)
def test_invalid_choices_stay_local(args):
    with patch("requests.Session.get") as get, pytest.raises(SystemExit) as exc:
        cli.run_cli(args)
    assert exc.value.code == 2
    get.assert_not_called()
