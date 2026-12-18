"""YouTube → MP3 conversion.

The bot process never imports yt_dlp. Every job runs `george.services.ytdlp_worker`
in a fresh Python process, with the auto-updated yt-dlp (if any) first on
PYTHONPATH. So:

* a yt-dlp update takes effect with the next job, without restarting the bot;
* a hanging download can be killed (threads can't be);
* each job has its own temporary directory, and the number of parallel jobs is capped.

When a job fails because yt-dlp looks outdated, the updater is asked for a newer
version right away and the job is retried once.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

import george
from george.errors import UserFacingError

if TYPE_CHECKING:
    from george.services.ytdlp_updater import YtDlpUpdater

log = logging.getLogger(__name__)

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
SHORT_HOSTS = {"youtu.be", "www.youtu.be"}
PATH_STYLES = {"shorts", "live", "embed", "v"}
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
BITRATES_KBPS = (192, 160, 128, 96, 64)
# Below this an MP3 starts to sound noticeably worse. When a link upload (Dropbox) is
# set up, songs that would need less to fit into Discord are uploaded at full quality.
MIN_ATTACH_KBPS = 128

# Folder that contains the `george` package, so the worker can import it even
# when the bot runs from a source checkout (George.py) without being installed.
PACKAGE_ROOT = Path(george.__file__).resolve().parent.parent

OUTDATED_HINT = (
    "YouTube changed something on their side and my downloader needs an update. "
    "The owner has been told. Try again later :("
)

# (substring in the lower-cased yt-dlp error, message for the user, notify owner?)
ERROR_HINTS: tuple[tuple[str, str, bool], ...] = (
    ("private video", "That video is private, I can't get it.", False),
    ("confirm your age", "That video is age-restricted, I can't get it.", False),
    ("age-restricted", "That video is age-restricted, I can't get it.", False),
    ("members-only", "That video is for channel members only.", False),
    ("join this channel", "That video is for channel members only.", False),
    ("not available in your country", "That video is blocked in my country.", False),
    ("blocked it in your country", "That video is blocked in my country.", False),
    ("premieres in", "That video hasn't premiered yet.", False),
    ("live event will begin", "That livestream hasn't started yet.", False),
    ("video unavailable", "That video is unavailable.", False),
    ("not a bot", "YouTube is blocking my requests right now. Try again later :(", True),
    ("nsig", OUTDATED_HINT, True),
    ("signature", OUTDATED_HINT, True),
    ("unable to extract", OUTDATED_HINT, True),
    ("requested format is not available", OUTDATED_HINT, True),
    ("http error 403", OUTDATED_HINT, True),
    ("javascript runtime", OUTDATED_HINT, True),
    ("please report this issue", OUTDATED_HINT, True),
)


# Pauses before the 2nd and 3rd attempt of a download that failed with a temporary
# error. YouTube regularly answers a request with HTTP 403 or drops the connection,
# and a fresh attempt (with freshly extracted URLs) usually works.
RETRY_BACKOFF_S: tuple[float, ...] = (2.0, 5.0)


def is_retryable_download_error(message: str) -> bool:
    """False for errors a retry can't fix (private, age-restricted, region-blocked, ...).
    Everything else, including HTTP 403 and timeouts, is worth another attempt."""
    lowered = message.lower()
    return not any(needle in lowered for needle, text, _ in ERROR_HINTS if text != OUTDATED_HINT)


class YtDlpOutdatedError(UserFacingError):
    """yt-dlp failed in a way that usually means YouTube changed and an update is needed."""

    def __init__(self, message: str = OUTDATED_HINT) -> None:
        super().__init__(message, notify_owner=True)


@dataclass(frozen=True, slots=True)
class Mp3Result:
    path: Path
    filename: str
    title: str
    duration_s: int
    bitrate_kbps: int
    ytdlp_version: str
    attempts: int = 1
    size_bytes: int = 0


def normalize_youtube_url(raw: str) -> str | None:
    """Return a canonical single-video URL, or None if `raw` isn't a YouTube video link.

    Playlist parameters are dropped, so `watch?v=X&list=Y` only fetches video X.
    """
    raw = raw.strip().strip("<>")
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower()

    video_id: str | None = None
    if host in SHORT_HOSTS:
        video_id = parsed.path.strip("/").split("/")[0]
    elif host in YOUTUBE_HOSTS:
        if parsed.path.rstrip("/") == "/watch":
            video_id = parse_qs(parsed.query).get("v", [None])[0]
        else:
            parts = parsed.path.strip("/").split("/")
            if len(parts) >= 2 and parts[0] in PATH_STYLES:
                video_id = parts[1]

    if video_id and VIDEO_ID_RE.match(video_id):
        return f"https://www.youtube.com/watch?v={video_id}"
    return None


def choose_bitrate(duration_s: float, max_bytes: int, headroom: float = 0.9) -> int | None:
    """Highest standard MP3 bitrate whose output fits into `max_bytes`, or None."""
    if duration_s <= 0:
        return None
    budget_kbps = max_bytes * 8 * headroom / duration_s / 1000
    for kbps in BITRATES_KBPS:
        if kbps <= budget_kbps:
            return kbps
    return None


def plan_bitrate(
    duration_s: float, max_bytes: int, link_max_bytes: int | None = None
) -> tuple[int, bool] | None:
    """Bitrate for a video and whether the result goes out as a link instead of a file.

    Without a link upload (`link_max_bytes` None) the best bitrate that fits into
    Discord is used, down to 64 kbps. With one, anything that would drop below
    MIN_ATTACH_KBPS is converted for the link instead (up to `link_max_bytes`).
    None means it doesn't fit anywhere.
    """
    fits = choose_bitrate(duration_s, max_bytes)
    if link_max_bytes is None or (fits is not None and fits >= MIN_ATTACH_KBPS):
        return (fits, False) if fits is not None else None
    for_link = choose_bitrate(duration_s, link_max_bytes)
    if for_link is None or (fits is not None and for_link <= fits):
        return (fits, False) if fits is not None else None
    return for_link, True


def safe_filename(title: str, extension: str = ".mp3") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "", title)
    cleaned = " ".join(cleaned.split()).strip(" .")[:100]
    return (cleaned or "audio") + extension


def explain_download_error(message: str) -> UserFacingError:
    lowered = message.lower()
    for needle, text, notify in ERROR_HINTS:
        if needle in lowered:
            if text == OUTDATED_HINT:
                return YtDlpOutdatedError()
            return UserFacingError(text, notify_owner=notify)
    return UserFacingError(
        "The MP3 download failed. The link may be invalid or YouTube blocked the request."
    )


def format_duration(seconds: int) -> str:
    minutes, secs = divmod(int(seconds), 60)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02d}:{secs:02d} h"
    return f"{minutes}:{secs:02d} min"


def _folder_size(folder: Path) -> int:
    total = 0
    for child in folder.rglob("*"):
        with contextlib.suppress(OSError):  # removed while we were looking
            total += child.stat().st_size
    return total


def error_from_worker(payload: dict[str, Any]) -> UserFacingError:
    message = str(payload.get("message") or "The conversion failed :(")
    if payload.get("outdated"):
        return YtDlpOutdatedError()
    return UserFacingError(message, notify_owner=bool(payload.get("notify_owner")))


class YouTubeService:
    def __init__(
        self,
        *,
        max_duration_s: int,
        max_concurrent: int,
        ffmpeg_location: str | None = None,
        job_timeout_s: float = 600,
        updater: YtDlpUpdater | None = None,
        retry_backoff_s: tuple[float, ...] = RETRY_BACKOFF_S,
        tmp_root: Path | None = None,
    ) -> None:
        """`max_duration_s` 0 means no limit. `job_timeout_s` is how long a job may
        go without progress (no file growing) before it's killed, so long videos can
        take as long as they need. `tmp_root` holds the temporary files (default: the
        system's temp folder, which on some systems lives in RAM)."""
        self.max_duration_s = max_duration_s
        self._ffmpeg_location = ffmpeg_location
        self._job_timeout_s = job_timeout_s
        self._tmp_root = tmp_root
        self.updater = updater
        self._retry_backoff_s = retry_backoff_s
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._active = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self.accepting = True

    @property
    def busy(self) -> bool:
        """True if a new job would have to wait for a free slot."""
        return self._semaphore.locked()

    @asynccontextmanager
    async def convert(
        self,
        url: str,
        *,
        max_bytes: int,
        link_max_bytes: int | None = None,
        on_update: Callable[[str], Awaitable[None]] | None = None,
    ) -> AsyncIterator[Mp3Result]:
        """Download `url` as MP3. The file is deleted when the `async with` block ends.

        `max_bytes` is Discord's upload limit. With `link_max_bytes` (a link upload such
        as Dropbox is set up) long songs keep their quality and may come out bigger
        than `max_bytes`, up to `link_max_bytes`; check `result.size_bytes`.

        `on_update(version)` is awaited if yt-dlp had to be updated during the job.
        """
        if not self.accepting:
            raise UserFacingError("I'm restarting right now. Try again in a minute.")
        if self._tmp_root is not None:
            self._tmp_root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix="george-mp3-", dir=self._tmp_root))
        self._active += 1
        self._idle.clear()
        try:
            async with self._semaphore:
                try:
                    result = await self._run_job(url, tmp, max_bytes, link_max_bytes)
                except YtDlpOutdatedError:
                    new_version = (
                        await self.updater.update_if_available(forced=True)
                        if self.updater
                        else None
                    )
                    if not new_version:
                        raise
                    if on_update:
                        await on_update(new_version)
                    _empty_dir(tmp)
                    result = await self._run_job(url, tmp, max_bytes, link_max_bytes)
            yield result
        finally:
            self._active -= 1
            if self._active == 0:
                self._idle.set()
            shutil.rmtree(tmp, ignore_errors=True)

    async def drain(self, timeout_s: float) -> None:
        """Stop accepting jobs and wait for running ones (used on shutdown)."""
        self.accepting = False
        try:
            await asyncio.wait_for(self._idle.wait(), timeout_s)
        except TimeoutError:
            log.warning("Shutting down with %d MP3 job(s) still running", self._active)

    def _worker_env(self) -> dict[str, str]:
        env = os.environ.copy()
        overlay = self.updater.active_path() if self.updater else None
        paths = [str(p) for p in (overlay, PACKAGE_ROOT) if p]
        if env.get("PYTHONPATH"):
            paths.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(paths)
        env["PYTHONIOENCODING"] = "utf-8"
        return env

    async def _run_job(
        self, url: str, tmp: Path, max_bytes: int, link_max_bytes: int | None = None
    ) -> Mp3Result:
        job = {
            "url": url,
            "tmp": str(tmp),
            "max_bytes": max_bytes,
            "link_max_bytes": link_max_bytes,
            "max_duration_s": self.max_duration_s,
            "ffmpeg_location": self._ffmpeg_location,
            "retry_backoff_s": list(self._retry_backoff_s),
        }
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "george.services.ytdlp_worker",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            env=self._worker_env(),
        )
        talk = asyncio.ensure_future(proc.communicate(json.dumps(job).encode()))
        poll_s = min(5.0, self._job_timeout_s / 4)
        last_size, last_progress = -1, time.monotonic()
        try:
            while True:
                done, _ = await asyncio.wait({talk}, timeout=poll_s)
                if done:
                    _, err = talk.result()
                    break
                # Downloading and converting make files in `tmp` grow. A job that
                # stops growing for `job_timeout_s` is stuck, however long it ran.
                size = await asyncio.to_thread(_folder_size, tmp)
                if size != last_size:
                    last_size, last_progress = size, time.monotonic()
                elif time.monotonic() - last_progress > self._job_timeout_s:
                    log.warning("MP3 job for %s made no progress, killing it", url)
                    await _kill(proc, talk)
                    raise UserFacingError("That got stuck for too long, so I gave up :(")
        except asyncio.CancelledError:
            await _kill(proc, talk)
            raise

        stderr = err.decode(errors="replace").strip()
        for line in stderr.splitlines():
            log.debug("worker: %s", line)

        result_file = tmp / "result.json"
        try:
            payload = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.error(
                "MP3 worker exited with %s and no result: %s", proc.returncode, stderr[-2000:]
            )
            raise UserFacingError("The conversion crashed :( The error was logged.") from None

        failed_attempts = payload.get("failed_attempts") or []
        if not payload.get("ok"):
            log.warning(
                "MP3 job for %s failed after %d attempt(s): %s",
                url,
                max(1, len(failed_attempts)),
                payload.get("detail") or payload.get("message"),
            )
            raise error_from_worker(payload)
        if failed_attempts:
            log.info(
                "MP3 job for %s worked on attempt %d; earlier attempts failed with: %s",
                url,
                len(failed_attempts) + 1,
                " | ".join(failed_attempts),
            )

        return Mp3Result(
            path=Path(payload["path"]),
            filename=safe_filename(payload["title"]),
            title=payload["title"],
            duration_s=int(payload["duration_s"]),
            bitrate_kbps=int(payload["bitrate_kbps"]),
            ytdlp_version=str(payload.get("ytdlp_version", "?")),
            attempts=len(failed_attempts) + 1,
            size_bytes=int(payload.get("size_bytes", 0)),
        )


async def _kill(proc: asyncio.subprocess.Process, talk: asyncio.Future[Any]) -> None:
    if proc.returncode is None:
        proc.kill()
    await proc.wait()
    talk.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await talk


def _empty_dir(folder: Path) -> None:
    for child in folder.iterdir():
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
