"""Dependency-free PixelDojo v1 media client for MoneyPrinterTurbo (Python 3.10+)."""

import json
import mimetypes
import os
import shutil
import ssl
import sys
import tempfile
import time
import uuid
from functools import lru_cache
from http.client import IncompleteRead
from pathlib import Path
from urllib import error, parse, request


@lru_cache(maxsize=1)
def tls_context():
    """Some macOS Blender builds ship OpenSSL without a default CA path."""
    context = ssl.create_default_context()
    if (
        sys.platform == "darwin"
        and not context.get_ca_certs()
        and not os.getenv("SSL_CERT_FILE")
        and not os.getenv("SSL_CERT_DIR")
        and Path("/etc/ssl/cert.pem").is_file()
    ):
        context.load_verify_locations("/etc/ssl/cert.pem")
    return context


class PixelDojoError(RuntimeError):
    pass


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def message(body):
    detail = body.get("error") or body.get("message")
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("code")
    return str(detail or "PixelDojo request failed")


def result_url(job):
    if job.get("status") == "failed":
        raise PixelDojoError(message(job))
    output = job.get("output") or {}
    images = output.get("images") or []
    url = output.get("video") or (images and images[0])
    if not isinstance(url, str) or not url.startswith("https://"):
        raise PixelDojoError("Missing HTTPS media URL")
    return url


class PixelDojo:
    origin = "https://pixeldojo.ai/api/v1"

    def __init__(self, key=None):
        self.key = (
            key if key is not None else os.getenv("PIXELDOJO_API_KEY", "")
        ).strip()
        if not self.key:
            raise PixelDojoError("Set PIXELDOJO_API_KEY or supply a PixelDojo key")
        self.http = request.build_opener(
            NoRedirect, request.HTTPSHandler(context=tls_context())
        )

    def _api(self, path, data=None, content_type="application/json", token=None):
        headers = {"Authorization": "Bearer " + self.key, "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = content_type
        if token:
            headers["Idempotency-Key"] = token
        req = request.Request(self.origin + path, data, headers)
        # Only file staging and reads can be retried without risking another charge.
        delays = (1, 3) if path == "/upload" or data is None else ()
        for attempt in range(len(delays) + 1):
            try:
                return self._read(req)
            except (OSError, IncompleteRead) as exc:
                if attempt == len(delays):
                    raise PixelDojoError(f"PixelDojo connection error: {exc}") from exc
                time.sleep(delays[attempt])

    def _read(self, req):
        try:
            with self.http.open(req, timeout=120) as response:
                return json.load(response)
        except error.HTTPError as exc:
            try:
                reason = message(json.load(exc))
            except (ValueError, AttributeError):
                reason = exc.reason
            finally:
                exc.close()
            raise PixelDojoError(f"PixelDojo HTTP {exc.code}: {reason}") from exc
        except ValueError as exc:
            raise PixelDojoError(
                f"PixelDojo connection or response error: {exc}"
            ) from exc

    def credits(self):
        return self._api("/credits")["credits"]

    def upload(self, path):
        path = Path(path)
        if path.stat().st_size > 200 * 1024**2:
            raise ValueError("Upload exceeds 200 MB")
        return self.upload_bytes(path.name, path.read_bytes())

    def upload_bytes(self, filename, data):
        mime = mimetypes.guess_type(filename)[0]
        if mime not in (
            "image/jpeg",
            "image/png",
            "image/webp",
            "image/gif",
            "video/mp4",
            "video/quicktime",
            "video/webm",
        ):
            raise ValueError("Use JPEG, PNG, WebP, GIF, MP4, MOV or WebM")
        limit = 200 if mime.startswith("video/") else 50
        if not data or len(data) > limit * 1024**2:
            raise ValueError(f"Expected a nonempty file up to {limit} MB")
        boundary = uuid.uuid4().hex
        name = "input" + mimetypes.guess_extension(mime)
        head = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"'
            f"\r\nContent-Type: {mime}\r\n\r\n"
        ).encode()
        body = b"".join([head, data, f"\r\n--{boundary}--\r\n".encode()])
        return self._api("/upload", body, "multipart/form-data; boundary=" + boundary)[
            "url"
        ]

    def submit(self, model, *, idempotency_key=None, **inputs):
        """One paid POST. Keep the same key only when recovering the same request."""
        return self._api(
            "/models/" + parse.quote(model, safe="") + "/run",
            json.dumps(inputs).encode(),
            token=idempotency_key or uuid.uuid4().hex,
        )

    def status(self, job_id):
        if not job_id or job_id in (".", ".."):
            raise ValueError("Invalid job ID")
        return self._api("/jobs/" + parse.quote(job_id, safe=""))

    def wait(self, job, *, timeout=5400, interval=3, check_cancel=None):
        job_id = job.get("jobId")
        if not job_id:
            raise PixelDojoError("Missing job ID")

        def poll():
            response = self.status(job_id)
            if not isinstance(response, dict) or response.get("jobId") != job_id:
                raise PixelDojoError("Unexpected job receipt")
            return response

        end = time.monotonic() + timeout
        if job.get("status") == "completed" and not job.get("output"):
            job = poll()
        while job.get("status") not in ("completed", "failed"):
            if check_cancel:
                check_cancel()
            if time.monotonic() >= end:
                raise PixelDojoError(
                    f"Timed out. Resume job {job_id} instead of resubmitting"
                )
            time.sleep(interval)
            job = poll()
        return result_url(job)

    @staticmethod
    def download(url, destination):
        """Stream without credentials and publish only a complete download."""
        if not url.startswith("https://"):
            raise ValueError("Expected HTTPS media")
        path = Path(destination)
        with (
            request.urlopen(url, timeout=300, context=tls_context()) as response,
            tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out,
        ):
            tmp = Path(out.name)
            try:
                shutil.copyfileobj(response, out)
                size = out.tell()
                if not size or size != int(
                    response.headers.get("Content-Length", size)
                ):
                    raise PixelDojoError("Incomplete media download")
                out.close()
                os.replace(tmp, path)
            finally:
                out.close()
                tmp.unlink(missing_ok=True)
        return path
