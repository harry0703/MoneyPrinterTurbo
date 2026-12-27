"""Small Magic Hour API client for preparing local materials."""

import os
import re
import time
import uuid
from pathlib import Path

import requests

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
FAILED = {"error", "canceled"}


class MagicHourError(RuntimeError):
    pass


def check_id(project_id):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", str(project_id or "")):
        raise MagicHourError("Unexpected Magic Hour project ID")
    return project_id


class MagicHour:
    origin = "https://api.magichour.ai/v1"

    def __init__(self, key=None):
        self.key = (key or os.getenv("MAGIC_HOUR_API_KEY", "")).strip()
        if not self.key:
            raise MagicHourError("Set MAGIC_HOUR_API_KEY")

    def _api(self, method, path, body=None, token=None):
        headers = {"Authorization": f"Bearer {self.key}"}
        if token:
            headers["Idempotency-Key"] = token
        # The API returns the original project when a key is repeated within
        # 24 hours, so a dropped connection can be retried without a second charge.
        delays = (1, 3) if method == "GET" or token else ()
        for attempt in range(len(delays) + 1):
            try:
                response = requests.request(
                    method,
                    self.origin + path,
                    json=body,
                    headers=headers,
                    timeout=(10, 60),
                    allow_redirects=False,
                )
                break
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt == len(delays):
                    raise MagicHourError(
                        f"Magic Hour connection failed: {type(exc).__name__}"
                    ) from None
                time.sleep(delays[attempt])
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code != 200 or not isinstance(data, dict):
            detail = data.get("message") if isinstance(data, dict) else None
            raise MagicHourError(
                f"Magic Hour HTTP {response.status_code}: {detail or 'request failed'}"
            )
        return data

    def upload(self, path):
        path = Path(path)
        item = {"type": "image", "extension": path.suffix.lower().lstrip(".")}
        target = self._api("POST", "/files/upload-urls", {"items": [item]})["items"][0]
        try:
            with path.open("rb") as stream:
                response = requests.put(
                    target["upload_url"],
                    data=stream,
                    timeout=(10, 300),
                    allow_redirects=False,
                )
        except requests.RequestException as exc:
            raise MagicHourError(
                f"Reference upload failed: {type(exc).__name__}"
            ) from None
        # Redirects are off, and response.ok is also true for a 3xx reply.
        if not 200 <= response.status_code < 300:
            raise MagicHourError(f"Reference upload failed: {response.status_code}")
        return target["file_path"]

    def submit(self, path, body):
        """Create one project and return its ID and credit cost."""
        project = self._api("POST", path, body, token=str(uuid.uuid4()))
        return check_id(project.get("id")), project.get("credits_charged")

    def wait(self, kind, project_id, *, timeout=1800, interval=5):
        end = time.monotonic() + timeout
        while True:
            project = self._api("GET", f"/{kind}-projects/{check_id(project_id)}")
            if project.get("id") != project_id:
                raise MagicHourError("Magic Hour returned a different project")
            status = project.get("status")
            if status == "complete":
                downloads = project.get("downloads") or []
                url = downloads[0].get("url") if downloads else None
                if not isinstance(url, str) or not url.startswith("https://"):
                    raise MagicHourError("Magic Hour returned no download link")
                return url
            if status in FAILED:
                detail = (project.get("error") or {}).get("message")
                raise MagicHourError(f"Project {project_id} {status}: {detail or ''}")
            if time.monotonic() >= end:
                raise MagicHourError(
                    f"Timed out. Resume project {project_id} instead of starting again"
                )
            time.sleep(interval)

    @staticmethod
    def download(url, destination):
        """Download the finished file without sending the API key."""
        size = 0
        try:
            with requests.get(url, stream=True, timeout=(10, 300)) as response:
                response.raise_for_status()
                expected = response.headers.get("Content-Length")
                with open(destination, "wb") as out:
                    for chunk in response.iter_content(1024 * 1024):
                        size += out.write(chunk)
        except requests.RequestException as exc:
            raise MagicHourError(f"Download failed: {type(exc).__name__}") from None
        if not size or (expected and size != int(expected)):
            raise MagicHourError("Incomplete media download")
        return Path(destination)
