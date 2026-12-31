from unittest.mock import patch
import pytest
import cli
from app.models.schema import VideoParams
from app.services import task as tm
from app.services.state import MemoryState

@pytest.mark.parametrize("terms", [" , ， ", ["", " ", "\t"], [" , ", "，"]])
def test_supplied_empty_search_terms_fail_before_reranking(terms):
    params = VideoParams(video_subject="Coffee", video_terms=terms)
    state = MemoryState()
    with (patch.object(tm.sm, "state", state),
          patch.object(tm.llm, "generate_terms") as generate,
          patch.object(tm.twelvelabs, "rerank_terms_by_subject") as rerank):
        result = tm.generate_terms("task-1", params, "Coffee script")
    assert result is None
    assert state.get_task("task-1")["state"] == tm.const.TASK_STATE_FAILED
    generate.assert_not_called()
    rerank.assert_not_called()

def test_empty_terms_are_removed_without_reordering_valid_terms():
    params = VideoParams(video_subject="Coffee", video_terms=" beans , ， roasting , ")
    with patch.object(tm.twelvelabs, "rerank_terms_by_subject", side_effect=lambda **kwargs: kwargs["search_terms"]) as rerank:
        result = tm.generate_terms("task-1", params, "Coffee script")
    assert result == ["beans", "roasting"]
    assert rerank.call_args.kwargs["search_terms"] == ["beans", "roasting"]


def test_cli_delimiters_do_not_request_automatic_term_generation():
    params = cli.build_video_params(cli.parse_args([
        "--video-subject", "Coffee", "--video-terms", " , ， ", "--stop-at", "terms",
    ]))
    with (patch.object(tm.sm, "state", MemoryState()),
          patch.object(tm.llm, "generate_terms", return_value=["coffee"]) as generate,
          patch.object(tm.twelvelabs, "rerank_terms_by_subject") as rerank):
        result = tm.generate_terms("task-1", params, "Coffee script")
    generate.assert_not_called()
    rerank.assert_not_called()
    assert result is None


def test_list_terms_keep_commas_within_a_prompt_and_repeated_topics():
    params = VideoParams(
        video_subject="Coffee",
        video_terms=[" beans ", ",", " New York, USA，night ", " ， ", "beans"],
        match_materials_to_script=True,
    )
    assert tm.generate_terms("task-1", params, "Coffee script") == [
        "beans", "New York, USA，night", "beans",
    ]
