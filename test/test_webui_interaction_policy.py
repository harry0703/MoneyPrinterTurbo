from unittest.mock import Mock

import pytest

from webui.features.tasks.manager import task_page
from webui.features.audio.voice_catalog import refresh_voice_catalog


@pytest.mark.parametrize("requested, expected", [(-1, 0), (0, 0), (1, 1), (99, 2)])
def test_task_page_clamps_and_keeps_all_records(requested, expected):
    tasks = list(range(25))
    visible, index, count = task_page(tasks, requested)
    assert index == expected
    assert count == 3
    assert visible == tasks[expected * 12:(expected + 1) * 12]


def test_task_page_empty():
    assert task_page([], 5) == ([], 0, 1)


def test_voice_catalog_preserves_data_and_retries_only_on_request():
    load = Mock(side_effect=[["voice-a"], None, ["voice-b"]])
    first = refresh_voice_catalog(None, load)
    assert first == {"voices": ("voice-a",), "unavailable": False}
    failed = refresh_voice_catalog(first, load, force=True)
    assert failed == {"voices": ("voice-a",), "unavailable": True}
    assert refresh_voice_catalog(failed, load) is failed
    assert load.call_count == 2
    assert refresh_voice_catalog(failed, load, force=True) == {
        "voices": ("voice-b",), "unavailable": False,
    }


def test_voice_catalog_first_failure_does_not_prevent_retry():
    load = Mock(side_effect=[None, ["voice-a"]])
    failed = refresh_voice_catalog(None, load)
    assert failed == {"voices": (), "unavailable": True}
    assert refresh_voice_catalog(failed, load) is failed
    assert refresh_voice_catalog(failed, load, force=True)["voices"] == ("voice-a",)


def test_voice_catalog_successful_empty_result_replaces_cached_voices():
    load = Mock(return_value=[])
    previous = {"voices": ("voice-a",), "unavailable": False}
    refreshed = refresh_voice_catalog(previous, load, force=True)
    assert refreshed == {"voices": (), "unavailable": False}
    assert refresh_voice_catalog(refreshed, load) is refreshed
    load.assert_called_once_with()
