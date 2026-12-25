import json
from unittest.mock import patch

import pytest

from app.services import llm


def test_terms_recovery_stops_after_first_array():
    response = 'Suggested visuals: ["ocean waves", "sailing boat"]\nRelated alternatives: ["beach"]'
    with patch.object(llm, "_generate_response", return_value=response) as provider:
        assert llm.generate_terms("Ocean", "A boat sails.", amount=2) == [
            "ocean waves", "sailing boat"
        ]
    assert provider.call_count == 1


def test_terms_recovery_skips_numeric_citations_in_prose():
    response = (
        'Sources [1][2]. Suggested visuals: ["ocean waves", "sailing boat"]\n'
        'Related alternatives: ["beach"]'
    )
    with patch.object(llm, "_generate_response", return_value=response) as provider:
        assert llm.generate_terms("Ocean", "A boat sails.") == ["ocean waves", "sailing boat"]
    assert provider.call_count == 1


@pytest.mark.parametrize("invalid", ["[1]", "[1, 2]", '[1, "boat"]', '[["boat"]]'])
def test_terms_recovery_retries_invalid_answer_instead_of_using_example(invalid):
    answers = [f'Terms: {invalid}\nExample: ["beach"]', '["ocean waves"]']
    with patch.object(llm, "_generate_response", side_effect=answers) as provider:
        assert llm.generate_terms("Ocean", "A boat sails.") == ["ocean waves"]
    assert provider.call_count == 2


@pytest.mark.parametrize("heading", ["Example:", "## Output Example:", "Examples:"])
def test_terms_recovery_retries_when_only_an_example_follows_a_citation(heading):
    answers = [f'The suggested keywords are [1].\n{heading} ["red car"]', '["ocean waves"]']
    with patch.object(llm, "_generate_response", side_effect=answers) as provider:
        assert llm.generate_terms("Ocean", "A boat sails.") == ["ocean waves"]
    assert provider.call_count == 2


def test_social_recovery_stops_after_first_object():
    metadata = {"title": "Ocean", "caption": "Go sailing", "hashtags": ["#ocean"]}
    response = f'Publishing copy: {json.dumps(metadata)}\nExample settings: {{"temperature": 0.2}}'
    assert llm._parse_social_metadata(response, "tiktok") == metadata
