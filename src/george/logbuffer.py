"""Recent log lines kept in memory for the owner-only `logs` command, plus redaction
of secrets before anything leaves the bot.

Deliberately no file access: the command can only show what is in this buffer,
so it can't be abused to read other files (e.g. `.env`).
"""

from __future__ import annotations

import logging
import re
import threading
import traceback
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

BUFFER_SIZE = 2000
REDACTED = "[redacted]"

LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


@dataclass(frozen=True, slots=True)
class LogLine:
    created: float
    level: int
    level_name: str
    logger: str
    message: str  # includes the traceback, if any

    def format(self) -> str:
        stamp = datetime.fromtimestamp(self.created).strftime("%Y-%m-%d %H:%M:%S")
        return f"{stamp} {self.level_name:<8} {self.logger}: {self.message}"


class LogBuffer(logging.Handler):
    """A logging handler that keeps the last `size` records in memory."""

    def __init__(self, size: int = BUFFER_SIZE) -> None:
        super().__init__(level=logging.NOTSET)
        self._lines: deque[LogLine] = deque(maxlen=size)
        self._lock_lines = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            if record.exc_info:
                message += "\n" + "".join(traceback.format_exception(*record.exc_info)).rstrip()
            line = LogLine(record.created, record.levelno, record.levelname, record.name, message)
        except Exception:  # never let logging break the bot
            self.handleError(record)
            return
        with self._lock_lines:
            self._lines.append(line)

    def recent(
        self, *, limit: int, min_level: int = logging.NOTSET, search: str | None = None
    ) -> list[LogLine]:
        """The newest `limit` matching lines, oldest first."""
        with self._lock_lines:
            lines = list(self._lines)
        needle = search.lower() if search else None
        matching = [
            line
            for line in lines
            if line.level >= min_level and (needle is None or needle in line.format().lower())
        ]
        return matching[-limit:] if limit > 0 else []


# The one buffer of this process; attached to the root logger by setup_logging().
LOG_BUFFER = LogBuffer()


class Redactor:
    """Removes secrets from text: known secret values, things that look like
    tokens/keys, and the user's home folder (Windows paths contain the user name)."""

    PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
        # Discord bot tokens: three base64 parts separated by dots.
        (re.compile(r"[A-Za-z\d_-]{23,30}\.[A-Za-z\d_-]{6,7}\.[A-Za-z\d_-]{27,45}"), REDACTED),
        # OAuth authorization headers ("Bot <token>" is caught by the pattern above).
        (re.compile(r"(?i)\b(bearer)(\s+)[A-Za-z\d._~+/=-]{8,}"), rf"\1\2{REDACTED}"),
        # key=value / "key": "value" pairs with secret-sounding keys.
        (
            re.compile(
                r"(?i)\b((?:access|refresh|auth|id)?_?token|client_secret|secret|password|passwd|"
                r"api_?key|authorization)(\"?'?\s*[=:]\s*\"?'?)[^\s\"'&,;}\]]+"
            ),
            rf"\1\2{REDACTED}",
        ),
        # Discord webhook and interaction URLs carry a token in the path.
        (re.compile(r"(/(?:webhooks|interactions)/\d+/)[A-Za-z\d._-]+"), rf"\1{REDACTED}"),
        # user:password@ in URLs.
        (re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@"), rf"\1{REDACTED}@"),
    )

    def __init__(self, secrets: Iterable[str | None] = (), home: str | None = None) -> None:
        # Longest first, so a secret that contains another is replaced as a whole.
        self._secrets = sorted({s for s in secrets if s and len(s) >= 6}, key=len, reverse=True)
        home = home if home is not None else str(Path.home())
        homes = {home, home.replace("\\", "/"), home.replace("/", "\\")} if len(home) > 3 else set()
        self._homes = sorted(homes, key=len, reverse=True)

    def __call__(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        for pattern, replacement in self.PATTERNS:
            text = pattern.sub(replacement, text)
        for home in self._homes:
            text = text.replace(home, "~")
        return text
