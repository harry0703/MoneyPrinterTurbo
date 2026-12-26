"""Generate or retrieve one PixelDojo asset for MoneyPrinterTurbo."""

import argparse
import json
import re
import sys
from pathlib import Path

from app.services import material_upload
from app.utils import utils

from .pixeldojo_client import PixelDojo


def prepare(
    client,
    *,
    job_id=None,
    prompt=None,
    video=False,
    seconds=5,
    image=None,
    approve=False,
):
    if job_id:
        if not re.fullmatch(r"job_[a-zA-Z0-9_-]+", job_id) or image or prompt:
            raise ValueError("Use a job ID by itself to resume.")
        job = client.status(job_id)
    else:
        if not approve or not (prompt or "").strip() or not 1 <= seconds <= 20:
            raise ValueError("Provide a prompt, 1–20 seconds and --spend-credits.")
        params = {"prompt": prompt.strip(), "aspect_ratio": "16:9"}
        model = "p-video" if video else "p-image"
        if video:
            params.update(duration=seconds, resolution="720p")
        if image:
            if Path(image).suffix.lower() not in {
                ".png",
                ".jpg",
                ".jpeg",
                ".webp",
                ".gif",
            }:
                raise ValueError("Choose a reference image.")
            ref = client.upload(image)
            if video:
                params["image"] = ref
            else:
                model = "p-image-edit"
                params["images"] = [ref]
        job = client.submit(model, **params)
        job_id = job["jobId"]
        print(
            f"To recover without spending again use --resume {job_id}",
            file=sys.stderr,
            flush=True,
        )
    if not re.fullmatch(r"job_[a-zA-Z0-9_-]+", job_id) or job.get("jobId") != job_id:
        raise ValueError("Unexpected job receipt")
    url = client.wait(job, timeout=900)
    root = Path(utils.storage_dir("local_videos", create=True))
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(dir=root) as tmp:
        media = client.download(url, Path(tmp) / "asset")
        with media.open("rb") as stream:
            header = stream.read(12)
        if header[4:8] == b"ftyp":
            ext = ".mp4"
        elif header.startswith(b"\xff\xd8\xff"):
            ext = ".jpg"
        elif header.startswith(b"\x89PNG"):
            ext = ".png"
        elif header[8:12] == b"WEBP":
            ext = ".webp"
        else:
            raise ValueError("Unsupported output format")
        dest = root / ("pixeldojo_" + job_id + ext)
        if ext == ".mp4":
            material_upload._validate_video(str(media))
        else:
            material_upload._validate_image(str(media), ext)
        media.replace(dest)
    return {"provider": "local", "url": str(dest), "duration": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prompt")
    mode.add_argument("--resume", dest="job_id")
    parser.add_argument("--video", action="store_true")
    parser.add_argument("--seconds", type=int, default=5)
    parser.add_argument("--image")
    parser.add_argument("--spend-credits", dest="approve", action="store_true")
    args = parser.parse_args()
    print(json.dumps(prepare(PixelDojo(), **vars(args))))
