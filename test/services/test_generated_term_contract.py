from unittest.mock import Mock

import pytest
from app.services import llm
from app.utils import utils


@pytest.mark.parametrize("ordered", [False, True])
def test_stock_prompt_allows_visual_queries_without_repeating_the_subject(monkeypatch, ordered):
    generate = Mock(return_value='["university campus", "student interview"]')
    monkeypatch.setattr(llm, "_generate_response", generate)

    terms = llm.generate_terms(
        "PhD applications",
        "Visit the campus. Attend an interview.",
        amount=2,
        match_script_order=ordered,
    )

    prompt = generate.call_args.args[0]
    assert "PhD applications" in prompt
    assert "always add the main subject" not in prompt
    assert "visible person" in prompt
    assert terms == ["university campus", "student interview"]


@pytest.mark.parametrize("ordered", [False, True])
def test_generated_terms_are_trimmed_and_bounded_before_material_search(monkeypatch, ordered):
    generate = Mock(return_value='[" ", " forest ", "", "city", "unrequested extra"]')
    monkeypatch.setattr(llm, "_generate_response", generate)
    assert llm.generate_terms("topic", "narration", amount=2, match_script_order=ordered) == ["forest", "city"]
    assert generate.call_count == 1


def test_blank_model_terms_retry_instead_of_reaching_stock_providers(monkeypatch):
    generate = Mock(side_effect=['["", "   "]', '["forest"]'])
    monkeypatch.setattr(llm, "_generate_response", generate)
    assert llm.generate_terms("topic", "narration", amount=2) == ["forest"]
    assert generate.call_count == 2


def test_ordered_repeated_topics_remain_valid(monkeypatch):
    monkeypatch.setattr(llm, "_generate_response", Mock(return_value='["forest", "city", "forest"]'))
    assert llm.generate_terms("topic", "narration", amount=3, match_script_order=True) == ["forest", "city", "forest"]


@pytest.mark.parametrize("ordered", [False, True])
def test_generated_term_limit_survives_the_keyword_field_round_trip(monkeypatch, ordered):
    generate = Mock(return_value='["forest, city，forest", "lake"]')
    monkeypatch.setattr(llm, "_generate_response", generate)

    terms = llm.generate_terms(
        "topic", "narration", amount=3, match_script_order=ordered, split_commas=True
    )

    assert utils.split_comma_separated_terms(", ".join(terms)) == ["forest", "city", "forest"]
    assert terms == ["forest", "city", "forest"]
    assert generate.call_count == 1


@pytest.mark.parametrize("split_commas", [False, True])
def test_delimiter_only_generated_terms_retry(monkeypatch, split_commas):
    generate = Mock(side_effect=['Suggested visuals: [" , ", "，"]', '["forest"]'])
    monkeypatch.setattr(llm, "_generate_response", generate)

    assert llm.generate_terms("topic", "narration", amount=2, split_commas=split_commas) == ["forest"]
    assert generate.call_count == 2
