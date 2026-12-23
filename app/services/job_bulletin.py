"""Draft a reviewable job bulletin from a public sample without an LLM."""

from datetime import datetime
from urllib.parse import urlencode

import requests


class BulletinError(Exception):
    """A provider failure safe to display without exposing the query URL."""


def _text(value):
    if not isinstance(value, str):
        raise ValueError
    return " ".join(value.split())


def draft_bulletin(keywords: str, location: str, language: str) -> tuple[str, dict]:
    search = {"keywords": keywords.strip(), "location": location.strip()}
    try:
        with requests.Session() as session:
            session.trust_env = False  # Never forward .netrc credentials.
            response = session.get(
                "https://tools.tensorust.com/research-feeds/linkedin-jobs",
                params={**search, "format": "json", "channel": "moneyprinter"},
                allow_redirects=False,
                timeout=30,
            )
    except requests.RequestException as exc:
        raise BulletinError("Public job feed unavailable") from exc

    if response.status_code != 200:
        raise BulletinError(f"Public job feed returned HTTP {response.status_code}")

    try:
        data = response.json()
        rows, status = data["items"], data["sample_status"]
        if (
            status["product"] != "linkedin-jobs"
            or not isinstance(rows, list)
            or len(rows) > 10
            or type(status["item_count"]) is not int
            or status["item_count"] != len(rows)
            or not isinstance(status["cap_reached"], bool)
        ):
            raise ValueError
        if not rows:
            raise BulletinError("No jobs in this public sample")
        day = datetime.fromisoformat(status["observed_at"]).date().isoformat()
        zh = language.lower().startswith("zh")
        lines = [
            f"领英公开职位速览。以下是 {day} 采集的部分招聘信息。"
            if zh else f"Here are some public LinkedIn listings sampled on {day}."
        ]
        sources = []
        for row in rows:
            if row["sample_id"] != status["id"] or row["observed_at"] != status["observed_at"]:
                raise ValueError
            prefix, _, job_id = _text(row["id"]).partition(":")
            title = _text(row["title"])
            if prefix != "linkedin" or not job_id.isascii() or not job_id.isdigit() or not title:
                raise ValueError
            fields = [title] + [_text(row[k]) for k in ("employer", "location", "salary") if row.get(k)]
            lines.append("，".join(fields) + "。" if zh else ", ".join(fields) + ".")
            sources.append(f"https://www.linkedin.com/jobs/view/{job_id}/")
        lines.append("申请前请核实职位是否仍然开放。" if zh else "Check each listing before applying.")
    except (ValueError, KeyError, TypeError) as exc:
        raise BulletinError("Invalid public job sample") from exc

    # Keep links out of narration and never follow them.
    metadata = {
        "observed_at": status["observed_at"],
        "cap_reached": status["cap_reached"],
        "sources": sources,
    }
    if status["cap_reached"]:
        metadata["report_url"] = "https://tools.tensorust.com/linkedin-jobs?channel=moneyprinter#" + urlencode(search)
    return "\n".join(lines), metadata
