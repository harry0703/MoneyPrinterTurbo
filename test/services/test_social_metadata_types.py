"""Exercise provider JSON through the social metadata endpoint without a live model."""

import json
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.asgi import app
from app.services import llm


def _metadata(*responses):
    with patch.object(
        llm, "_generate_response", side_effect=[json.dumps(item) for item in responses]
    ) as generate:
        response = TestClient(app).post(
            "/api/v1/social-metadata",
            json={"video_subject": "Travel", "platform": "youtube_shorts"},
        )
    assert response.status_code == 200
    assert generate.call_count == len(responses)
    return response.json()["data"]


def test_malformed_values_do_not_reach_the_caption_or_displace_real_tags():
    result = _metadata(
        {
            "title": "Travel",
            "caption": {"text": "Draft"},
            "hashtags": [None, True, {"tag": "Bad"}, ["Nested"], "Travel", "#旅", 2027],
        }
    )
    assert result == {
        "title": "Travel",
        "caption": "",
        "hashtags": ["#Travel", "#旅", "#2027"],
    }


def test_no_usable_text_retries_instead_of_publishing_json_values():
    valid = {"title": "Travel", "caption": "Go by train.", "hashtags": ["#Rail"]}
    result = _metadata({"title": ["Draft"], "caption": False}, valid)
    assert result == valid
