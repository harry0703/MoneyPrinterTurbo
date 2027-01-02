"""AI background music through useapi.net.

useapi.net is a third-party API; the music is generated on the user's own
account at the selected service and uses that account's credits.  One
instrumental track is generated per output video from a text prompt, then
looped or trimmed to the video length so MPT's usual fade-out lands at the end
of the video.

``SERVICES`` lists the music services.  Each entry holds only what differs
between them; input checks, the default prompt, fitting, validation, masking
and temporary files are shared.  The module implements the video music provider
interface used by ``task._VIDEO_MUSIC_PROVIDERS``: ``is_enabled``,
``generate_bgm``, ``validate_generation_access`` and ``MAX_PROMPT_LENGTH``.
"""

from __future__ import annotations

import math
import os
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from app.config import config
from app.services import bgm as bgm_service
from app.services import useapi_audio
from app.utils import utils


FLOWMUSIC_URL = f"{useapi_audio.DEFAULT_BASE_URL}/flowmusic"
ACEMUSIC_URL = f"{useapi_audio.DEFAULT_BASE_URL}/acemusic"
MUREKA_URL = f"{useapi_audio.DEFAULT_BASE_URL}/mureka"
MINIMAX_URL = f"{useapi_audio.DEFAULT_BASE_URL}/minimax"
TEMPOLOR_URL = f"{useapi_audio.DEFAULT_BASE_URL}/tempolor"
DEFAULT_MODEL = "flowmusic:lyria-3.5"
MAX_PROMPT_LENGTH = 2000
MAX_SUBJECT_LENGTH = 300
MAX_VIDEO_DURATION_SECONDS = 3600
FIT_TIMEOUT_SECONDS = 300


class UseAPIMusicError(RuntimeError):
    """Music generation, download or local processing failed.

    The message and job id are masked like ``UseAPIAudioError``: job and track
    ids carry the account email.
    """

    def __init__(self, message: str = "", job_id: str = ""):
        super().__init__(useapi_audio.safe_text(message))
        self.job_id = useapi_audio.safe_job_id(job_id)


class UseAPIMusicAccessError(UseAPIMusicError):
    """Generation is certain to fail: bad model, token or no working account."""


@dataclass(frozen=True, slots=True)
class MusicService:
    """What one music service does differently.

    ``count_accounts`` reads the connected accounts without spending credits and
    returns how many work.  ``payload`` builds the body posted to ``submit_url``
    and must ask for an instrumental track.  ``job_id`` reads the id from the
    submission answer.  ``wait`` takes that answer and returns the finished
    record, polling only the id it already has.  ``find_track`` returns the
    finished record's track, or an empty mapping.  ``download`` saves the track
    in any format FFmpeg reads.

    ``max_prompt_length`` is the service's prompt limit, and
    ``model_prompt_lengths`` lowers it for single models.  ``pick_account``
    returns extra payload fields that name the account, for a service that
    needs one when several are connected.  ``answer_list_key`` names the key a
    bare JSON array answer is read under, and ``accepted_statuses`` lists
    non-2xx submission statuses that still prove the request was accepted.
    """

    label: str
    models: Mapping[str, str]
    submit_url: str
    count_accounts: Callable[[str], int]
    payload: Callable[[str, str], dict[str, Any]]
    job_id: Callable[[dict[str, Any]], str]
    wait: Callable[[dict[str, Any], str], dict[str, Any]]
    find_track: Callable[[dict[str, Any]], Mapping[str, Any]]
    download: Callable[[Mapping[str, Any], str, str, str], None]
    max_prompt_length: int = MAX_PROMPT_LENGTH
    model_prompt_lengths: Mapping[str, int] = field(default_factory=dict)
    pick_account: Callable[[str], dict[str, Any]] | None = None
    answer_list_key: str = ""
    accepted_statuses: frozenset[int] = frozenset()

    def prompt_limit(self, model: str) -> int:
        return self.model_prompt_lengths.get(model, self.max_prompt_length)


def _https_url(value: Any) -> str:
    """``value`` when it is an https link, else an empty string."""
    return value if isinstance(value, str) and value.startswith("https://") else ""


def _failure_detail(record: Mapping[str, Any], api_token: str) -> str:
    """Why a job failed: its error text, else the service's status name."""
    if not record.get("error") and not record.get("message"):
        name = record.get("statusLabel") or record.get("status_name")
        if isinstance(name, str) and name.strip():
            return useapi_audio.payload_error({"error": name}, 200, api_token)
    return useapi_audio.payload_error(record, 200, api_token)


def _make_wait(
    label: str,
    job_url: Callable[[str], str],
    job_id: Callable[[dict[str, Any]], str],
    track: Callable[[dict[str, Any]], Mapping[str, Any]],
    classify: Callable[[Mapping[str, Any]], str] = useapi_audio.job_state,
    first_record: Callable[[dict[str, Any]], Mapping[str, Any]] = lambda answer: answer,
) -> Callable[[dict[str, Any], str], dict[str, Any]]:
    """Build a service's ``wait``: use the submission answer if it is already
    final, else poll the one job id it holds.  ``classify`` reads that
    service's own status words."""

    def wait(answer: dict[str, Any], api_token: str) -> dict[str, Any]:
        identifier = job_id(answer)
        record = first_record(answer)
        state = classify(record)
        if state == "failed":
            raise UseAPIMusicError(
                f"useapi.net {label} generation failed: "
                f"id={useapi_audio.safe_job_id(identifier) or 'unknown'}, "
                f"{_failure_detail(record, api_token)}",
                job_id=identifier,
            )
        if state == "completed" and track(dict(record)):
            return dict(record)
        if not identifier:
            raise useapi_audio.UseAPIAudioUnconfirmedError(
                "useapi.net accepted the music request without a job id"
            )
        finished = useapi_audio.wait_for_job(
            job_url(identifier), api_token, identifier, classify
        )
        if finished is None:
            raise UseAPIMusicError(
                f"useapi.net {label} job failed: "
                f"id={useapi_audio.safe_job_id(identifier)}",
                job_id=identifier,
            )
        return finished

    return wait


def _flowmusic_accounts(api_token: str) -> int:
    return len(useapi_audio.account_map(f"{FLOWMUSIC_URL}/accounts", "Google Flow Music", api_token))


def _flowmusic_payload(prompt: str, model: str) -> dict[str, Any]:
    return {"prompt": prompt, "instrumental": True, "model": model, "mode": "async"}


def _jobid(answer: dict[str, Any]) -> str:
    return str(answer.get("jobid") or "").strip()


def _flowmusic_track(record: dict[str, Any]) -> Mapping[str, Any]:
    clips = record.get("clips")
    for clip in clips if isinstance(clips, list) else []:
        if isinstance(clip, dict) and clip.get("clip"):
            return clip
    return {}


_flowmusic_wait = _make_wait(
    "Google Flow Music",
    lambda job_id: f"{FLOWMUSIC_URL}/jobs/{useapi_audio.path_segment(job_id)}",
    _jobid,
    _flowmusic_track,
)


def _flowmusic_download(
    track: Mapping[str, Any], output_path: str, api_token: str, job_id: str
) -> None:
    try:
        useapi_audio.download(
            f"{FLOWMUSIC_URL}/music/download"
            f"?id={useapi_audio.path_segment(track['clip'])}&format=mp3",
            output_path,
            api_token=api_token,
            job_id=job_id,
        )
    except useapi_audio.UseAPIAudioError:
        # The clip's own signed m4a link is the same track; try it once.
        audio_url = track.get("audio_url")
        if not (isinstance(audio_url, str) and audio_url.startswith("https://")):
            raise
        logger.warning(
            "useapi.net Google Flow Music MP3 download failed; using the track's "
            f"own link: id={useapi_audio.safe_job_id(job_id)}"
        )
        useapi_audio.download(audio_url, output_path, job_id=job_id)


# --- ACE Music: job field "jobid", songs[].taskId, status "succeeded" ---------


def _acemusic_accounts(api_token: str) -> int:
    accounts = useapi_audio.account_map(f"{ACEMUSIC_URL}/accounts", "ACE Music", api_token)
    return sum(
        str(account.get("health") or "").strip().lower() != "error"
        for account in accounts.values()
    )


def _acemusic_payload(prompt: str, model: str) -> dict[str, Any]:
    # An instrumental comes from the "your own texts" way: the style carries
    # the prompt, and no lyrics are sent.  The request makes two songs.
    return {
        "mode": "generate",
        "style": prompt,
        "instrumental": True,
        "model": model,
        "async": True,
    }


def _acemusic_track(record: dict[str, Any]) -> Mapping[str, Any]:
    songs = record.get("songs")
    for song in songs if isinstance(songs, list) else []:
        if (
            isinstance(song, dict)
            and str(song.get("status") or "").strip().lower() == "succeeded"
            and (_https_url(song.get("playUrl")) or _https_url(song.get("audioUrl")))
        ):
            return song
    return {}


_acemusic_wait = _make_wait(
    "ACE Music",
    lambda job_id: f"{ACEMUSIC_URL}/jobs/{useapi_audio.path_segment(job_id)}",
    _jobid,
    _acemusic_track,
)


def _acemusic_download(
    track: Mapping[str, Any], output_path: str, api_token: str, job_id: str
) -> None:
    # playUrl is the direct MP3 link, fresh from the last read; audioUrl may
    # redirect, which the download does not follow.
    link = _https_url(track.get("playUrl")) or _https_url(track.get("audioUrl"))
    try:
        useapi_audio.download(link, output_path, job_id=job_id)
    except useapi_audio.UseAPIAudioError:
        song_id = str(track.get("songId") or "")
        if not song_id:
            raise
        logger.warning(
            "useapi.net ACE Music track link failed; asking for the MP3 link: "
            f"id={useapi_audio.safe_job_id(job_id)}"
        )
        answer = useapi_audio.get_json(
            f"{ACEMUSIC_URL}/music/download"
            f"?songId={useapi_audio.path_segment(song_id)}&format=mp3",
            api_token,
        )
        fresh = (
            _https_url(answer.get("playUrl")) or _https_url(answer.get("url"))
            if isinstance(answer, dict)
            else ""
        )
        if not fresh:
            raise
        useapi_audio.download(fresh, output_path, job_id=job_id)


# --- Mureka: job field "jobid", songs under response.songs, "mp3_url" ---------


def _mureka_accounts(api_token: str) -> int:
    return len(useapi_audio.account_map(f"{MUREKA_URL}/accounts", "Mureka", api_token))


def _mureka_pick_account(api_token: str) -> dict[str, Any]:
    # With several accounts connected Mureka needs the account named.
    try:
        account = useapi_audio.first_working_account(
            f"{MUREKA_URL}/accounts", "Mureka", api_token
        )
    except useapi_audio.UseAPIAudioAccessError as exc:
        raise UseAPIMusicAccessError(str(exc)) from exc
    return {"account": account}


def _mureka_payload(prompt: str, model: str) -> dict[str, Any]:
    return {"prompt": prompt, "model": model, "async": True}


def _mureka_track(record: dict[str, Any]) -> Mapping[str, Any]:
    body = record.get("response")
    songs = (body if isinstance(body, dict) else record).get("songs")
    for song in songs if isinstance(songs, list) else []:
        if isinstance(song, dict) and _https_url(song.get("mp3_url")):
            return song
    return {}


_mureka_wait = _make_wait(
    "Mureka",
    lambda job_id: f"{MUREKA_URL}/jobs/{useapi_audio.path_segment(job_id)}",
    _jobid,
    _mureka_track,
)


def _mureka_download(
    track: Mapping[str, Any], output_path: str, api_token: str, job_id: str
) -> None:
    useapi_audio.download(_https_url(track.get("mp3_url")), output_path, job_id=job_id)


# --- MiniMax: job field "musicId", numeric status 0 to 4, "audio_url" ---------


def _minimax_accounts(api_token: str) -> int:
    accounts = useapi_audio.account_map(f"{MINIMAX_URL}/accounts", "MiniMax", api_token)
    return sum(account.get("supportMusic") is not False for account in accounts.values())


def _minimax_payload(prompt: str, model: str) -> dict[str, Any]:
    return {
        "prompt": prompt,
        "instrumental": True,
        "model": model,
        "quantity": 1,
        "stream": False,
    }


def _minimax_first(answer: Mapping[str, Any]) -> Mapping[str, Any]:
    """The first track of the submission answer (a JSON array of tracks)."""
    tracks = answer.get("tracks")
    first = tracks[0] if isinstance(tracks, list) and tracks else {}
    return first if isinstance(first, dict) else {}


def _minimax_job_id(answer: dict[str, Any]) -> str:
    return str(_minimax_first(answer).get("musicId") or "").strip()


def _minimax_state(record: Mapping[str, Any]) -> str:
    """0 pending and 1 processing are running, 2 is completed, 3 failed and
    4 rejected by content moderation."""
    status = record.get("status")
    if isinstance(status, bool) or not isinstance(status, int):
        return "unknown"
    if status in (0, 1):
        return "active"
    if status == 2:
        return "completed"
    if status in (3, 4):
        return "failed"
    return "unknown"


def _minimax_track(record: dict[str, Any]) -> Mapping[str, Any]:
    if _minimax_state(record) == "completed" and _https_url(record.get("audio_url")):
        return record
    return {}


_minimax_wait = _make_wait(
    "MiniMax",
    lambda job_id: f"{MINIMAX_URL}/music/{useapi_audio.path_segment(job_id)}",
    _minimax_job_id,
    _minimax_track,
    _minimax_state,
    _minimax_first,
)


def _minimax_download(
    track: Mapping[str, Any], output_path: str, api_token: str, job_id: str
) -> None:
    useapi_audio.download(_https_url(track.get("audio_url")), output_path, job_id=job_id)


# --- TemPolor: job field "job_id" (answer "jobs"), status 0..9 / 10..29 / 30+ --


def _tempolor_benched(account: Mapping[str, Any]) -> bool:
    """Whether TemPolor refused more songs on the account for today."""
    until = account.get("benchedUntil")
    if not until:
        return False
    try:
        moment = datetime.fromisoformat(str(until).replace("Z", "+00:00"))
    except ValueError:
        return True
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment > datetime.now(timezone.utc)


def _tempolor_accounts(api_token: str) -> int:
    accounts = useapi_audio.account_map(f"{TEMPOLOR_URL}/accounts", "TemPolor", api_token)
    return sum(not _tempolor_benched(account) for account in accounts.values())


def _tempolor_payload(prompt: str, model: str) -> dict[str, Any]:
    return {"prompt": prompt, "model_instrumental": model}


def _tempolor_job_id(answer: dict[str, Any]) -> str:
    """The first of the answer's ``jobs``; the request makes two tracks."""
    jobs = answer.get("jobs")
    for job in jobs if isinstance(jobs, list) else []:
        if isinstance(job, str) and job.strip():
            return job.strip()
    return ""


def _tempolor_state(record: Mapping[str, Any]) -> str:
    status = record.get("status")
    if isinstance(status, bool) or not isinstance(status, int) or status < 0:
        return "unknown"
    if status < 10:
        return "active"
    if status < 30:
        return "failed"
    return "completed"


def _tempolor_track(record: dict[str, Any]) -> Mapping[str, Any]:
    return record if _tempolor_state(record) == "completed" else {}


_tempolor_wait = _make_wait(
    "TemPolor",
    lambda job_id: f"{TEMPOLOR_URL}/music/{useapi_audio.path_segment(job_id)}",
    _tempolor_job_id,
    _tempolor_track,
    _tempolor_state,
)


def _tempolor_download(
    track: Mapping[str, Any], output_path: str, api_token: str, job_id: str
) -> None:
    answer = useapi_audio.get_json(
        f"{TEMPOLOR_URL}/music/download/{useapi_audio.path_segment(job_id)}"
        "?file_format=mp3",
        api_token,
    )
    link = _https_url(answer.get("url")) if isinstance(answer, dict) else ""
    if not link:
        raise UseAPIMusicError(
            "useapi.net TemPolor returned no download link: "
            f"id={useapi_audio.safe_job_id(job_id)}",
            job_id=job_id,
        )
    # The signed link is TemPolor's own; the token is not sent to it.
    useapi_audio.download(link, output_path, job_id=job_id)


# Service id -> service.  The id is the part before ":" in the saved model
# choice, so it must stay stable.
SERVICES: dict[str, MusicService] = {
    "flowmusic": MusicService(
        label="Google Flow Music",
        # lyria-3.5 is Google's current flagship; lyria-3-pro is the API's default.
        models={"lyria-3.5": "Lyria 3.5", "lyria-3-pro": "Lyria 3 Pro"},
        submit_url=f"{FLOWMUSIC_URL}/music",
        count_accounts=_flowmusic_accounts,
        payload=_flowmusic_payload,
        job_id=_jobid,
        wait=_flowmusic_wait,
        find_track=_flowmusic_track,
        download=_flowmusic_download,
    ),
    # Two songs per request; the first is used.  ACE-Step v1.5 XL is free of
    # ACE Music credits on every plan.  The style is at most 1000 characters,
    # and 512 on ACE-Step.
    "acemusic": MusicService(
        label="ACE Music",
        models={
            "acemusic-v1": "v1",
            "acemusic-v1.1": "v1.1 Preview",
            "ace-step-1.5-xl": "ACE-Step v1.5 XL",
        },
        submit_url=f"{ACEMUSIC_URL}/music",
        count_accounts=_acemusic_accounts,
        payload=_acemusic_payload,
        job_id=_jobid,
        wait=_acemusic_wait,
        find_track=_acemusic_track,
        download=_acemusic_download,
        max_prompt_length=1000,
        model_prompt_lengths={"ace-step-1.5-xl": 512},
    ),
    # Two songs per request; the first is used.  The prompt is at most 1000
    # characters.
    "mureka": MusicService(
        label="Mureka",
        models={
            "V9.5": "V9.5",
            "V9": "V9",
            "V8": "V8",
            "O2": "O2",
            "V7.6": "V7.6",
            "V7.5-all": "V7.5-all",
        },
        submit_url=f"{MUREKA_URL}/music/create-instrumental",
        count_accounts=_mureka_accounts,
        payload=_mureka_payload,
        job_id=_jobid,
        wait=_mureka_wait,
        find_track=_mureka_track,
        download=_mureka_download,
        max_prompt_length=1000,
        pick_account=_mureka_pick_account,
    ),
    # The submission answer is a JSON array with one track (quantity 1).
    "minimax": MusicService(
        label="MiniMax",
        models={"music-3.0": "Music 3.0", "music-2.6": "Music 2.6"},
        submit_url=f"{MINIMAX_URL}/music/create",
        count_accounts=_minimax_accounts,
        payload=_minimax_payload,
        job_id=_minimax_job_id,
        wait=_minimax_wait,
        find_track=_minimax_track,
        download=_minimax_download,
        answer_list_key="tracks",
    ),
    # Two tracks per request; the first is used.  A 418 answer means TemPolor
    # made the tracks but could not schedule their updates; the ids it lists
    # are read, never submitted again.
    "tempolor": MusicService(
        label="TemPolor",
        models={"i4": "i4"},
        submit_url=f"{TEMPOLOR_URL}/music/instrumental",
        count_accounts=_tempolor_accounts,
        payload=_tempolor_payload,
        job_id=_tempolor_job_id,
        wait=_tempolor_wait,
        find_track=_tempolor_track,
        download=_tempolor_download,
        accepted_statuses=frozenset({418}),
    ),
}
# "<service>:<model>", the value saved in useapi_music_model -> display label.
MODELS = {
    f"{service_id}:{model}": f"{service.label}: {label}"
    for service_id, service in SERVICES.items()
    for model, label in service.models.items()
}


def get_api_key(settings: Mapping[str, Any] | None = None) -> str:
    return useapi_audio.get_api_key(settings)


def is_enabled(settings: Mapping[str, Any] | None = None) -> bool:
    return useapi_audio.is_enabled(settings)


def model_choice(settings: Mapping[str, Any] | None = None) -> str:
    """The configured ``<service>:<model>``, or the default when none is set.

    An unknown value is an error: falling back could spend the credits of an
    account the user did not choose.
    """
    settings = config.app if settings is None else settings
    value = str(settings.get("useapi_music_model", "") or "").strip() or DEFAULT_MODEL
    if value not in MODELS:
        raise UseAPIMusicAccessError(
            f"Unsupported useapi_music_model: {value}; use one of: {', '.join(MODELS)}"
        )
    return value


def _selected_service(
    settings: Mapping[str, Any] | None = None,
) -> tuple[MusicService, str]:
    service_id, _, model = model_choice(settings).partition(":")
    return SERVICES[service_id], model


def prompt_limit_for_model(choice: str) -> int:
    """The prompt limit of a saved ``<service>:<model>`` choice.

    An unknown choice gets the shared limit; ``model_choice`` rejects it
    before any request.
    """
    service_id, _, model = str(choice or "").partition(":")
    service = SERVICES.get(service_id)
    return service.prompt_limit(model) if service else MAX_PROMPT_LENGTH


def prompt_limit(settings: Mapping[str, Any] | None = None) -> int:
    """The prompt limit of the configured service and model."""
    try:
        return prompt_limit_for_model(model_choice(settings))
    except UseAPIMusicError:
        return MAX_PROMPT_LENGTH


def default_prompt(
    subject: str = "", script: str = "", max_length: int = MAX_PROMPT_LENGTH
) -> str:
    """A background music prompt for a video about ``subject``.

    Used when the user leaves the music style empty; the script's opening
    stands in for a missing subject.  The topic is shortened so the prompt
    fits ``max_length``, the selected service's limit.
    """
    topic = " ".join(str(subject or "").split()) or " ".join(str(script or "").split())
    prompt = (
        "Instrumental background music for a short narrated video. Steady, "
        "unobtrusive and warm, with a mood that fits the topic, mixed to sit "
        "under a voice-over; no vocals."
    )
    marker = " Topic: "
    room = min(MAX_SUBJECT_LENGTH, max_length - len(prompt) - len(marker))
    if topic and room > 0:
        if len(topic) > room:
            topic = topic[:room].rsplit(" ", 1)[0] or topic[:room]
        prompt += marker + topic
    return prompt


def test_connection(settings: Mapping[str, Any] | None = None) -> int:
    """Check the token and count the selected service's accounts (no credits).

    ``settings`` are the values to check, such as the settings page's pending
    selection; without them the saved configuration is used.
    """
    service, _model = _selected_service(settings)
    api_token = get_api_key(settings)
    if not api_token:
        raise UseAPIMusicAccessError(f"{service.label} requires a useapi.net API token")
    try:
        healthy = service.count_accounts(api_token)
    except useapi_audio.UseAPIAudioError as exc:
        if exc.status_code in {401, 403}:
            raise UseAPIMusicAccessError(str(exc)) from exc
        raise UseAPIMusicError(str(exc)) from exc
    if not healthy:
        raise UseAPIMusicAccessError(
            f"No working {service.label} account is connected to this useapi.net token"
        )
    logger.info(f"useapi.net {service.label} check succeeded: accounts={healthy}")
    return healthy


def validate_generation_access() -> None:
    """Stop before the script and voice-over when the music cannot be generated.

    An unknown model, a rejected token or no connected account is certain to
    fail; a network error proves nothing, so it only logs a warning and
    generation decides.
    """
    try:
        test_connection()
    except UseAPIMusicAccessError:
        raise
    except UseAPIMusicError as exc:
        logger.warning(
            "useapi.net music preflight was inconclusive; generation will "
            f"verify access: error={exc}"
        )


def _generate_track(
    service: MusicService, model: str, prompt: str, output_path: str
) -> str:
    """Generate one instrumental track and download it; return the job id."""
    api_token = useapi_audio.require_api_key()
    logger.info(
        f"requesting useapi.net {service.label} background music: "
        f"model={model}, prompt_length={len(prompt)}"
    )
    body = service.payload(prompt, model)
    if service.pick_account:
        # A free read before the paid request: a failure here starts nothing.
        body.update(service.pick_account(api_token))
    response = useapi_audio.post(service.submit_url, body, api_token)
    # A rejected answer that carries a job record keeps its jobid in the error.
    answer = useapi_audio.check_submission(
        response,
        api_token,
        service.label,
        list_key=service.answer_list_key,
        accepted_statuses=service.accepted_statuses,
    )
    job_id = service.job_id(answer)
    logger.info(
        f"useapi.net {service.label} request accepted: "
        f"id={useapi_audio.safe_job_id(job_id) or 'unknown'}"
    )
    try:
        track = service.find_track(service.wait(answer, api_token))
        if not track:
            raise UseAPIMusicError(
                f"useapi.net {service.label} job completed without a track: "
                f"id={useapi_audio.safe_job_id(job_id)}",
                job_id=job_id,
            )
        service.download(track, output_path, api_token, job_id)
    except useapi_audio.UseAPIAudioError as exc:
        # The request was accepted: whatever fails now, the error keeps the id.
        if exc.job_id:
            raise
        raise type(exc)(str(exc), job_id=job_id, status_code=exc.status_code) from exc
    return job_id


def _run_fit_ffmpeg(command: list[str], deadline: float) -> None:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(0, deadline - time.monotonic()),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise UseAPIMusicError("fitting the music track to the video timed out") from exc
    except OSError as exc:
        raise UseAPIMusicError("failed to run FFmpeg for the music track") from exc
    if result.returncode != 0:
        detail = (result.stderr or "").strip().replace("\n", " ")[-500:]
        raise UseAPIMusicError(f"failed to fit the music track to the video: {detail}")


def _fit_to_duration(source_path: str, output_path: str, duration: float) -> None:
    """Loop or trim the track to ``duration`` seconds and encode it as MP3."""
    ffmpeg = [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y"]
    limit = ["-t", f"{duration:.3f}"]
    deadline = time.monotonic() + FIT_TIMEOUT_SECONDS

    # Reopening MP3/AAC packets to loop them replays encoder delay and padding.
    # Spool decoded samples once instead of caching the entire track in RAM.
    # Limit even a long source to the requested length and MP3's rates/layouts.
    with tempfile.TemporaryDirectory(
        prefix=".useapi-music-pcm-", dir=os.path.dirname(output_path) or "."
    ) as tmp:
        pcm = os.path.join(tmp, "track.wav")
        _run_fit_ffmpeg([
            *ffmpeg, "-protocol_whitelist", useapi_audio.AUDIO_PROTOCOL_WHITELIST,
            "-format_whitelist", useapi_audio.AUDIO_FORMAT_WHITELIST, "-i", source_path,
            *limit, "-vn", "-af",
            "aformat=sample_rates=48000|44100|32000|24000|22050|16000|12000|11025|8000:"
            "channel_layouts=stereo|mono",
            "-codec:a", "pcm_f32le", pcm,
        ], deadline)
        _run_fit_ffmpeg([
            *ffmpeg, "-protocol_whitelist", "file", "-format_whitelist", "wav",
            "-stream_loop", "-1", "-i", pcm, *limit, "-vn", "-codec:a", "libmp3lame",
            "-q:a", "2", output_path,
        ], deadline)


def _validate_track(file_path: str, message: str, job_id: str) -> None:
    """Fully decode ``file_path`` with MPT's background music validator."""
    try:
        bgm_service.validate_audio_file(file_path, timeout_seconds=120)
    except (bgm_service.BgmUploadError, bgm_service.BgmServiceError) as exc:
        raise UseAPIMusicError(f"{message}: id={job_id}", job_id=job_id) from exc


def _temporary_file(output_dir: str, name: str) -> str:
    descriptor, file_path = tempfile.mkstemp(
        prefix=f".useapi-music-{name}-", suffix=".mp3", dir=output_dir
    )
    os.close(descriptor)
    return file_path


def _remove_file(file_path: str) -> None:
    if file_path and os.path.exists(file_path):
        try:
            os.remove(file_path)
        except OSError as exc:
            logger.warning(f"failed to remove useapi.net music temporary file: {exc}")


def generate_bgm(
    video_path: str,
    output_path: str,
    video_duration: float,
    prompt: str = "",
) -> str:
    """Generate an instrumental track as long as the video; return ``output_path``.

    ``video_path`` is part of the provider interface; the services work from the
    text prompt alone, so the video is not uploaded.
    """
    service, model = _selected_service()
    if not get_api_key():
        raise UseAPIMusicError(f"{service.label} requires a useapi.net API token")
    try:
        duration = float(video_duration)
    except (TypeError, ValueError) as exc:
        raise UseAPIMusicError("background music video duration is invalid") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise UseAPIMusicError("background music video duration is invalid")
    if duration > MAX_VIDEO_DURATION_SECONDS:
        raise UseAPIMusicError(
            "useapi.net background music supports videos up to "
            f"{MAX_VIDEO_DURATION_SECONDS} seconds"
        )
    limit = service.prompt_limit(model)
    prompt = str(prompt or "").strip() or default_prompt(max_length=limit)
    if len(prompt) > limit:
        raise UseAPIMusicError(
            f"{service.label} background music prompt exceeds {limit} characters"
        )

    output_dir = os.path.dirname(os.path.abspath(output_path))
    track_path = fitted_path = job_id = ""
    try:
        os.makedirs(output_dir, exist_ok=True)
        track_path = _temporary_file(output_dir, "track")
        fitted_path = _temporary_file(output_dir, "fitted")
        try:
            job_id = _generate_track(service, model, prompt, track_path)
        except useapi_audio.UseAPIAudioError as exc:
            raise UseAPIMusicError(str(exc), job_id=exc.job_id) from exc
        # The download is remote content: check that it is self-contained,
        # decodable audio (not a playlist or other media) before FFmpeg
        # processes it, then check the fitted result the same way.
        _validate_track(
            track_path, f"{service.label} returned a file that is not audio", job_id
        )
        _fit_to_duration(track_path, fitted_path, duration)
        _validate_track(
            fitted_path, f"{service.label} returned audio that FFmpeg cannot decode", job_id
        )
        os.replace(fitted_path, output_path)
        fitted_path = ""
        logger.info(
            f"useapi.net {service.label} background music ready: "
            f"id={useapi_audio.safe_job_id(job_id)}, output={output_path}, "
            f"duration={duration:.1f}s"
        )
        return output_path
    except OSError as exc:
        raise UseAPIMusicError(
            f"background music file operation failed: {exc}", job_id=job_id
        ) from exc
    finally:
        _remove_file(track_path)
        _remove_file(fitted_path)
