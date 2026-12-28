"""Titles and captions that are too long for a platform end at a whole word."""

import json
from unittest.mock import MagicMock, mock_open, patch

import pytest

from app.services import llm
from app.services.upload_post import UploadPostService

# A YouTube Shorts title has 100 characters: 95 here, and 5 of the text after it.
LEAD = "word " * 19
UPLOAD_CONFIG = {
    "upload_post_enabled": True,
    "upload_post_api_key": "test-key",
    "upload_post_username": "testuser",
}


def _title(title):
    answer = json.dumps({"title": title, "caption": "Watch this."})
    return llm._parse_social_metadata(answer, "youtube_shorts")["title"]


@pytest.mark.parametrize(
    "title,expected",
    [
        (LEAD + "Forever", LEAD.strip()),
        (LEAD + "caffe\u0300 now", LEAD.strip()),
        (LEAD + "किताबी", LEAD.strip()),
        (LEAD + "I don't know", LEAD + "I"),
        (LEAD + "to $1,000", LEAD + "to"),
        (LEAD + "a $1,000 car", LEAD + "a"),
        (LEAD + "well-known facts", LEAD.strip()),
        (LEAD + "좋은 아침입니다", LEAD + "좋은"),
        ("早" * 96 + "YouTube频道", "早" * 96),
    ],
)
def test_a_long_title_leaves_out_the_word_that_does_not_fit(title, expected):
    assert _title(title) == expected


@pytest.mark.parametrize(
    "title,expected",
    [
        (LEAD + "Tokyo now", LEAD + "Tokyo"),
        (LEAD + "cafe\u0301 now", LEAD + "cafe\u0301"),
        (LEAD + "early!", LEAD + "early"),
        (LEAD + "Tokyo", LEAD + "Tokyo"),
        ("早" * 130, "早" * 100),
        (LEAD + "早上好早上好早上好", LEAD + "早上好早上"),
        # No spaces between words, or no word that ends within the limit.
        ("สวัสดีครับ" * 13, "สวัสดีครับ" * 10),
        ("x" * 130, "x" * 100),
    ],
)
def test_a_long_title_is_otherwise_cut_at_the_limit(title, expected):
    assert _title(title) == expected


def test_a_script_used_as_caption_ends_at_a_word():
    script = "word " * 439 + "Forever and ever."

    metadata = llm._fallback_social_metadata("Subject", script, "tiktok")

    assert metadata["caption"] == ("word " * 439).strip()


def test_uploaded_texts_end_at_a_word():
    # A YouTube caption may have 5,000 characters, a title for all platforms 2,200.
    response = MagicMock(status_code=200)
    response.json.return_value = {
        "success": True,
        "results": {"youtube": {"success": True}},
    }
    with (
        patch("app.services.upload_post.config.app", UPLOAD_CONFIG),
        patch("app.services.upload_post.os.path.exists", return_value=True),
        patch("builtins.open", mock_open(read_data=b"video")),
        patch("app.services.upload_post.requests.post", return_value=response) as post,
    ):
        UploadPostService().upload_video(
            "video.mp4",
            "word " * 439 + "Forever and ever.",
            platforms=["youtube"],
            youtube_extra={"youtube_title": LEAD + "Forever"},
        )

    data = dict(post.call_args.kwargs["data"])
    assert data["title"] == ("word " * 439).strip()
    assert data["youtube_title"] == LEAD.strip()
