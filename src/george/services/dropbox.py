"""Upload files that are too big for Discord to Dropbox and share a link.

George only touches one folder (`FOLDER`): with an "App folder" Dropbox app that is
`Apps/<app name>/George MP3`. Uploaded files are deleted again after `keep_days`,
which also ends their links, so the free 2 GB don't fill up.

Setup (once): see `python -m george.dropbox_setup`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp

from george.errors import UserFacingError

log = logging.getLogger(__name__)

API_URL = "https://api.dropboxapi.com"
CONTENT_URL = "https://content.dropboxapi.com"
FOLDER = "/George MP3"
# A single /files/upload call takes at most 150 MB.
MAX_UPLOAD_BYTES = 150 * 1024 * 1024

UPLOAD_FAILED = (
    "The MP3 is too big for Discord and the upload to Dropbox failed :( The owner has been told."
)


def dropbox_arg(value: dict[str, Any]) -> str:
    """JSON for the Dropbox-API-Arg header: HTTP headers must be ASCII, so Dropbox
    wants every other character (and DEL) escaped as \\uXXXX."""
    return json.dumps(value, ensure_ascii=True).replace("\x7f", "\\u007f")


def remote_name(filename: str, now: datetime) -> str:
    """Unique-ish, sortable name in the George folder, e.g. `2026-12-18 1530 Song.mp3`."""
    cleaned = "".join(ch for ch in filename if ch.isprintable()).strip(" .") or "audio.mp3"
    return f"{FOLDER}/{now:%Y-%m-%d %H%M%S} {cleaned}"


class DropboxService:
    max_upload_bytes = MAX_UPLOAD_BYTES

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        app_key: str,
        app_secret: str,
        refresh_token: str,
        keep_days: int = 7,
        api_url: str = API_URL,
        content_url: str = CONTENT_URL,
        upload_timeout_s: float = 600,
    ) -> None:
        self._session = session
        self._app_key = app_key
        self._app_secret = app_secret
        self._refresh_token = refresh_token
        self.keep_days = keep_days
        self._api_url = api_url.rstrip("/")
        self._content_url = content_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=30)
        self._upload_timeout = aiohttp.ClientTimeout(total=upload_timeout_s)
        self._token: str | None = None
        self._token_expires = 0.0

    async def share(self, path: Path, filename: str) -> str:
        """Upload `path` as `filename` and return a link anyone can open."""
        size = await asyncio.to_thread(lambda: path.stat().st_size)
        try:
            remote = await self._upload(path, size, remote_name(filename, datetime.now(UTC)))
            url = await self._link(remote)
        except (aiohttp.ClientError, TimeoutError, KeyError, ValueError, DropboxError) as exc:
            log.error("Dropbox upload of %s failed: %r", filename, exc)
            raise UserFacingError(UPLOAD_FAILED, notify_owner=True) from exc
        log.info("Uploaded %s to Dropbox (%d bytes)", remote, size)
        try:
            await self.cleanup()
        except (aiohttp.ClientError, TimeoutError, KeyError, ValueError, DropboxError) as exc:
            log.warning("Dropbox cleanup failed: %r", exc)
        return url

    async def cleanup(self, now: datetime | None = None) -> int:
        """Delete MP3s in the George folder that are older than `keep_days`."""
        cutoff = (now or datetime.now(UTC)) - timedelta(days=self.keep_days)
        old: list[str] = []
        try:
            page = await self._rpc("/2/files/list_folder", {"path": FOLDER})
        except DropboxError as exc:
            if "not_found" in str(exc):
                return 0  # nothing uploaded yet
            raise
        while True:
            for entry in page.get("entries", []):
                if entry.get(".tag") != "file" or not entry["name"].lower().endswith(".mp3"):
                    continue
                modified = datetime.fromisoformat(entry["server_modified"].replace("Z", "+00:00"))
                if modified < cutoff:
                    old.append(entry["path_lower"])
            if not page.get("has_more"):
                break
            page = await self._rpc("/2/files/list_folder/continue", {"cursor": page["cursor"]})
        if old:
            await self._rpc("/2/files/delete_batch", {"entries": [{"path": p} for p in old]})
            log.info("Deleted %d old MP3(s) from Dropbox", len(old))
        return len(old)

    # -- Dropbox API -------------------------------------------------------------

    async def _access_token(self) -> str:
        if self._token and time.monotonic() < self._token_expires:
            return self._token
        async with self._session.post(
            f"{self._api_url}/oauth2/token",
            data={"grant_type": "refresh_token", "refresh_token": self._refresh_token},
            auth=aiohttp.BasicAuth(self._app_key, self._app_secret),
            timeout=self._timeout,
        ) as resp:
            payload = await resp.json(content_type=None)
            if resp.status != 200:
                raise DropboxError(f"token refresh failed: HTTP {resp.status} {payload}")
        self._token = payload["access_token"]
        self._token_expires = time.monotonic() + int(payload.get("expires_in", 14400)) - 60
        return self._token

    async def _rpc(self, endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
        async with self._session.post(
            f"{self._api_url}{endpoint}",
            json=body,
            headers={"Authorization": f"Bearer {await self._access_token()}"},
            timeout=self._timeout,
        ) as resp:
            text = await resp.text()
            if resp.status != 200:
                raise DropboxError(f"{endpoint}: HTTP {resp.status} {text[:500]}")
            return json.loads(text) if text else {}

    async def _upload(self, path: Path, size: int, remote: str) -> str:
        if size > MAX_UPLOAD_BYTES:
            raise DropboxError(f"file has {size} bytes, more than one upload allows")
        arg = {"path": remote, "mode": "add", "autorename": True, "mute": True}
        with path.open("rb") as fh:
            async with self._session.post(
                f"{self._content_url}/2/files/upload",
                data=fh,
                headers={
                    "Authorization": f"Bearer {await self._access_token()}",
                    "Dropbox-API-Arg": dropbox_arg(arg),
                    "Content-Type": "application/octet-stream",
                },
                timeout=self._upload_timeout,
            ) as resp:
                text = await resp.text()
                if resp.status != 200:
                    raise DropboxError(f"upload: HTTP {resp.status} {text[:500]}")
        return json.loads(text)["path_lower"]

    async def _link(self, remote: str) -> str:
        try:
            payload = await self._rpc(
                "/2/sharing/create_shared_link_with_settings", {"path": remote}
            )
            return payload["url"]
        except DropboxError as exc:
            if "shared_link_already_exists" not in str(exc):
                raise
        links = await self._rpc(
            "/2/sharing/list_shared_links", {"path": remote, "direct_only": True}
        )
        return links["links"][0]["url"]


class DropboxError(Exception):
    """The Dropbox API answered with an error."""
