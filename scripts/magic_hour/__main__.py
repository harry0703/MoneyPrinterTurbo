"""Generate or retrieve one Magic Hour image or clip for MoneyPrinterTurbo."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from app.services import material_upload
from app.utils import utils

from .magic_hour_client import IMAGE_EXTENSIONS, MagicHour, check_id


def request_for(client, *, prompt, video, seconds, aspect, image):
    style = {"prompt": prompt}
    if not video:
        return "/ai-image-generator", {
            "image_count": 1,
            "aspect_ratio": aspect,
            "resolution": "1k",
            "style": style,
        }
    if image:
        return "/image-to-video", {
            "end_seconds": seconds,
            "assets": {"image_file_path": client.upload(image)},
            "style": style,
        }
    return "/text-to-video", {
        "end_seconds": seconds,
        "aspect_ratio": aspect,
        "style": style,
    }


def media_extension(path):
    with path.open("rb") as stream:
        header = stream.read(12)
    if header[4:8] == b"ftyp":
        return ".mp4"
    if header.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if header.startswith(b"\x89PNG"):
        return ".png"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return ".webp"
    raise ValueError("Unsupported output format")


def prepare(
    client,
    *,
    project_id=None,
    prompt=None,
    video=False,
    seconds=5,
    aspect="9:16",
    image=None,
    approve=False,
):
    kind = "video" if video else "image"
    if project_id:
        check_id(project_id)
        if image:
            raise ValueError("Use --resume without --image.")
    else:
        prompt = (prompt or "").strip()
        if not approve or not prompt or not 1 <= seconds <= 60:
            raise ValueError("Provide a prompt, 1-60 seconds and --spend-credits.")
        if image:
            if not video:
                raise ValueError("Use --image together with --video.")
            if Path(image).suffix.lower() not in IMAGE_EXTENSIONS:
                raise ValueError("Choose a PNG, JPEG or WebP reference image.")
            if not Path(image).is_file():
                raise ValueError("Reference image not found.")
        path, body = request_for(
            client,
            prompt=prompt,
            video=video,
            seconds=seconds,
            aspect=aspect,
            image=image,
        )
        project_id, credits = client.submit(path, body)
        flag = " --video" if video else ""
        print(
            f"Used {credits} credits. To recover without spending again use "
            f"--resume {project_id}{flag}",
            file=sys.stderr,
            flush=True,
        )
    url = client.wait(kind, project_id)
    root = Path(utils.storage_dir("local_videos", create=True))
    with TemporaryDirectory(dir=root) as tmp:
        media = client.download(url, Path(tmp) / "asset")
        ext = media_extension(media)
        if (ext == ".mp4") != video:
            raise ValueError(f"Expected {kind} output")
        if video:
            material_upload._validate_video(str(media))
        else:
            material_upload._validate_image(str(media), ext)
        destination = root / f"magic_hour_{project_id}{ext}"
        media.replace(destination)
    return {"provider": "local", "url": str(destination), "duration": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prompt")
    mode.add_argument("--resume", dest="project_id", metavar="PROJECT_ID")
    parser.add_argument("--video", action="store_true")
    parser.add_argument("--seconds", type=int, default=5)
    parser.add_argument("--aspect", choices=("9:16", "16:9", "1:1"), default="9:16")
    parser.add_argument("--image", help="animate this image, together with --video")
    parser.add_argument("--spend-credits", dest="approve", action="store_true")
    args = parser.parse_args()
    print(json.dumps(prepare(MagicHour(), **vars(args))))
