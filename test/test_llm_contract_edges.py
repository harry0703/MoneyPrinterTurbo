"""Shared LLM failure-boundary contracts without SDK or network calls."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import pytest

from app.providers.llm import response, transport


def test_nested_json_policy_restores_prose_validation_after_exception():
    with response._json_answer():
        response._reject_truncated_response("length", "fixture")
        with pytest.raises(RuntimeError, match="parse failed"):
            with response._json_answer():
                response._reject_truncated_response("MAX_TOKENS", "fixture")
                raise RuntimeError("parse failed")
        # Exiting the inner context must restore the outer JSON policy.
        response._reject_truncated_response("length", "fixture")

    with pytest.raises(ValueError, match="cut off"):
        response._reject_truncated_response("length", "fixture")


def test_json_policy_is_isolated_from_parallel_prose_request():
    with ThreadPoolExecutor(max_workers=1) as executor:
        with response._json_answer():
            response._reject_truncated_response("length", "fixture")
            future = executor.submit(response._reject_truncated_response, "length", "fixture")
            with pytest.raises(ValueError, match="cut off"):
                future.result(timeout=5)


def test_transport_cleanup_continues_after_failure_without_logging_secret():
    broken = Mock()
    broken.close.side_effect = RuntimeError("private-fixture-token")
    healthy = Mock()

    with patch.object(transport.logger, "warning") as warning:
        transport.close_transport(None, object(), broken, healthy)
    broken.close.assert_called_once_with()
    healthy.close.assert_called_once_with()
    warning.assert_called_once()
    assert "RuntimeError" in warning.call_args.args[0]
    assert "private-fixture-token" not in warning.call_args.args[0]


@pytest.mark.parametrize("timeout,retries,expected", [
    (None, None, {}),
    (30, None, {"timeout": 30}),
    (None, 0, {"max_retries": 0}),
    (30, 0, {"timeout": 30, "max_retries": 0}),
])
def test_connection_test_transport_options_do_not_change_normal_defaults(timeout, retries, expected):
    assert transport.sdk_transport_options(timeout, retries) == expected
