"""Owner-only `logs` command: shows recent log lines, privately and with secrets removed.

Safety rules:
* Only bot owners (OWNER_IDS, or the application's owner) may use it; the check
  runs in the bot, so Discord roles or permissions can't bypass it.
* The answer is only visible to the owner: an ephemeral reply for /logs, a DM for $logs.
* It reads nothing but the in-memory log buffer: no files, no paths, no shell.
* Tokens, keys, Discord webhook/interaction URLs, the secret values from the
  configuration and the home folder path are redacted.
* Every use is logged and reported to the owner log channel.
* LOGS_COMMAND=false removes the command entirely.
"""

from __future__ import annotations

import io
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Literal

import discord
from discord import app_commands
from discord.ext import commands

from george.errors import UserFacingError
from george.logbuffer import LEVELS, LOG_BUFFER, LogBuffer, Redactor

if TYPE_CHECKING:
    from george.bot import GeorgeBot

log = logging.getLogger(__name__)

MAX_LINES = 500
INLINE_LIMIT = 1900


def render_logs(
    buffer: LogBuffer,
    redact: Redactor,
    *,
    lines: int,
    level: str,
    search: str | None,
) -> tuple[str, str, int]:
    """(header, redacted log text, number of lines) for the given filters."""
    entries = buffer.recent(limit=lines, min_level=LEVELS[level], search=search or None)
    header = f"Last {len(entries)} log line(s), level {level} and above"
    if search:
        header += f", containing “{search}”"
    text = redact("\n".join(entry.format() for entry in entries))
    return header, text or "(no matching log lines)", len(entries)


class Logs(commands.Cog):
    def __init__(self, bot: GeorgeBot, buffer: LogBuffer = LOG_BUFFER) -> None:
        self.bot = bot
        self.buffer = buffer
        settings = bot.settings
        self.redact = Redactor(
            [
                settings.discord_token,
                settings.reddit_client_secret,
                settings.reddit_client_id,
                settings.dropbox_app_secret,
                settings.dropbox_refresh_token,
            ]
        )

    @commands.hybrid_command(
        name="logs",
        description="Owner only: my recent log lines (only you can see them)",
        hidden=True,  # not listed in $help
    )
    @app_commands.describe(
        lines=f"How many lines (1-{MAX_LINES}, default 50)",
        level="Only lines of this level and above (default: info)",
        search="Only lines containing this text, e.g. mp3",
    )
    @app_commands.default_permissions(administrator=True)  # hides /logs from normal members
    @commands.is_owner()  # the real check: only bot owners
    async def logs(
        self,
        ctx: commands.Context,
        lines: commands.Range[int, 1, MAX_LINES] = 50,
        level: Literal["debug", "info", "warning", "error"] = "info",
        *,
        search: str | None = None,
    ) -> None:
        header, text, count = render_logs(
            self.buffer, self.redact, lines=lines, level=level, search=search
        )
        log.info(
            "Logs requested by %s (%s): %d line(s), level %s, search %r",
            ctx.author,
            ctx.author.id,
            count,
            level,
            search,
        )
        await self.bot.notify_owner(f"📜 {ctx.author} looked at the logs ({count} line(s)).")

        def build() -> dict:
            # A fresh File per send: a discord.File can only be sent once.
            if len(header) + len(text) + 10 <= INLINE_LIMIT and "```" not in text:
                return {"content": f"{header}\n```\n{text}\n```"}
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            return {
                "content": header,
                "file": discord.File(io.BytesIO(text.encode("utf-8")), f"george-logs-{stamp}.txt"),
            }

        if ctx.interaction is not None:
            await ctx.send(**build(), ephemeral=True)
            return
        try:
            await ctx.author.send(**build())
        except discord.Forbidden:
            raise UserFacingError(
                "I can't send you a DM. Allow DMs from server members, or use /logs "
                "(only you will see the answer)."
            ) from None
        if ctx.guild is not None:
            await ctx.send("I sent you the logs as a DM 📬")


async def setup(bot: GeorgeBot) -> None:
    await bot.add_cog(Logs(bot))
