import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import imageio_ffmpeg
import pytest
import requests

from app.services import video_task_download

FULL, CUT_SHORT = "full", "cut short"


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    path = tmp_path_factory.mktemp("clip") / "fixture.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
            "-i", "color=c=blue:s=64x36:d=2:r=4", "-c:v", "libx264", str(path),
        ],
        check=True, capture_output=True,
    )
    return path.read_bytes()


@pytest.fixture
def download(clip, monkeypatch, tmp_path):
    monkeypatch.setattr(video_task_download, "RETRY_BASE_SECONDS", 0)

    def run(*replies):
        replies = iter(replies)
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                reply = next(replies)
                self.send_response(200 if isinstance(reply, str) else reply)
                self.send_header("Content-Length", str(len(clip)))
                self.end_headers()
                # Close before the promised length, as a dropped connection does.
                self.wfile.write(clip if reply == FULL else clip[:200])

            def log_message(self, *args):
                pass

        output = tmp_path / "output"
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = video_task_download.download_content(
                    requests.request, provider="test", task_id="paid-task",
                    url=f"http://127.0.0.1:{server.server_port}/content",
                    headers={"Authorization": "Bearer key"}, output_dir=output,
                )
            except Exception as exc:
                result = exc
            finally:
                server.shutdown()
                thread.join(timeout=5)
        return result, seen, [path.read_bytes() for path in output.glob("*")]

    return run


@pytest.mark.parametrize("failure", [CUT_SHORT, 408, 429, 503])
def test_interrupted_download_of_a_paid_video_is_retried(download, clip, failure):
    result, seen, files = download(failure, FULL)

    assert not isinstance(result, Exception), result
    assert result[1] == pytest.approx(2, abs=0.3)
    assert seen == ["Bearer key"] * 2
    assert files == [clip]


def test_download_stops_after_the_last_attempt(download):
    result, seen, files = download(*[CUT_SHORT] * video_task_download.DOWNLOAD_ATTEMPTS)

    assert isinstance(result, requests.RequestException)
    assert len(seen) == video_task_download.DOWNLOAD_ATTEMPTS
    assert files == []


@pytest.mark.parametrize("status", [401, 404])
def test_definite_download_failure_is_not_retried(download, status):
    result, seen, _ = download(status)

    assert isinstance(result, ValueError) and f"HTTP {status}" in str(result)
    assert len(seen) == 1
