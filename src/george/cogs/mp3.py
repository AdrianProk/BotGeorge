"""YouTube → MP3."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from george.bot import guild_upload_limit, upload_limit
from george.cogs.sources import find_youtube_url, replied_message, youtube_url_in_message
from george.errors import UserFacingError, truncate
from george.services.youtube import Mp3Result, format_duration

log = logging.getLogger(__name__)

Send = Callable[..., Awaitable[Any]]

if TYPE_CHECKING:
    from george.bot import GeorgeBot
    from george.services.dropbox import DropboxService


MISSING_LINK = "Put a YouTube link behind the command, or reply to a message that has one."


def with_channel_fallback(send: Send, channel: Any, user: Any) -> Send:
    """Slash commands and right-click menus can only answer for 15 minutes; a long mix
    can take longer. Then answer in the channel instead and mention the person."""

    async def wrapped(content: str | None = None, **kwargs: Any) -> Any:
        try:
            return await send(content, **kwargs)
        except discord.HTTPException as exc:
            if exc.status not in (401, 404) or channel is None:
                raise
            log.info("Interaction expired, answering in the channel instead")
            if isinstance(kwargs.get("file"), discord.File):
                kwargs["file"].reset()
            kwargs.pop("ephemeral", None)
            return await channel.send(
                truncate(f"{user.mention} {content or ''}"),
                allowed_mentions=discord.AllowedMentions(users=[user]),
                **kwargs,
            )

    return wrapped


def _mb(size: int) -> str:
    return f"{size / (1024 * 1024):.1f} MB"


async def deliver(
    send: Send, result: Mp3Result, max_bytes: int, dropbox: DropboxService | None
) -> None:
    """Attach the MP3 if it fits into Discord, otherwise share a Dropbox link."""
    caption = (
        f"**{discord.utils.escape_markdown(result.title)}** "
        f"({format_duration(result.duration_s)}, {result.bitrate_kbps} kbps)"
    )
    if result.size_bytes <= max_bytes or dropbox is None:
        try:
            await send(
                truncate(f"Here is your Mp3 :) {caption}"),
                file=discord.File(result.path, filename=result.filename),
            )
            return
        except discord.HTTPException as exc:
            # 413: bigger than Discord's limit after all (it changes with boosts).
            if exc.status != 413 or dropbox is None:
                raise
    url = await dropbox.share(result.path, result.filename)
    days = dropbox.keep_days
    await send(
        truncate(
            f"Here is your Mp3 :) {caption}\n"
            f"It's {_mb(result.size_bytes)}, too big for Discord, so here's a download link "
            f"(works for {days} day{'s' if days != 1 else ''}): {url}"
        )
    )


class Mp3(commands.Cog):
    def __init__(self, bot: GeorgeBot) -> None:
        self.bot = bot
        self._busy_users: set[int] = set()  # one conversion per person at a time
        self.menu = app_commands.ContextMenu(name="Convert to MP3", callback=self.mp3_menu)

    async def cog_load(self) -> None:
        self.bot.tree.add_command(self.menu)

    async def cog_unload(self) -> None:
        self.bot.tree.remove_command(self.menu.name, type=self.menu.type)

    async def convert_and_send(self, send: Send, user_id: int, url: str, max_bytes: int) -> None:
        if user_id in self._busy_users:
            raise UserFacingError(
                "You already have a conversion running. Wait until it's finished :)"
            )
        self._busy_users.add(user_id)
        try:
            youtube = self.bot.youtube
            await send(
                "I'm busy with other songs, you're in the queue. Give me a moment…"
                if youtube.busy
                else "Alright, give me a moment……"
            )

            async def on_update(version: str) -> None:
                await send(
                    f"YouTube changed something, so I updated my downloader to {version}. Trying again…"
                )
                await self.bot.notify_owner(
                    f"⬆️ yt-dlp updated after a failed download: now {version}"
                )

            dropbox = self.bot.dropbox
            async with youtube.convert(
                url,
                max_bytes=max_bytes,
                link_max_bytes=dropbox.max_upload_bytes if dropbox else None,
                on_update=on_update,
            ) as result:
                await deliver(send, result, max_bytes, dropbox)
        finally:
            self._busy_users.discard(user_id)

    @commands.hybrid_command(
        name="mp3",
        description="Send me a YouTube link (or reply to one) and I'll get you the MP3",
    )
    @app_commands.describe(link="The YouTube link")
    @commands.cooldown(2, 60, commands.BucketType.user)
    async def mp3(self, ctx: commands.Context, link: str | None = None) -> None:
        url = find_youtube_url(link) if link else None
        if url is None and link is None:
            replied = await replied_message(ctx)
            url = youtube_url_in_message(replied) if replied else None
        if url is None:
            raise UserFacingError("That's not a YouTube video link." if link else MISSING_LINK)
        send = (
            with_channel_fallback(ctx.send, ctx.channel, ctx.author)
            if ctx.interaction
            else ctx.send
        )
        async with ctx.typing():
            await self.convert_and_send(send, ctx.author.id, url, upload_limit(ctx))

    @app_commands.checks.cooldown(2, 60, key=lambda i: i.user.id)
    async def mp3_menu(self, interaction: discord.Interaction, message: discord.Message) -> None:
        url = youtube_url_in_message(message)
        if url is None:
            raise UserFacingError("That message has no YouTube video link.")
        await interaction.response.defer(thinking=True)
        await self.convert_and_send(
            with_channel_fallback(interaction.followup.send, interaction.channel, interaction.user),
            interaction.user.id,
            url,
            guild_upload_limit(interaction.guild),
        )

    @commands.hybrid_command(
        name="ytdlp", description="Owner only: check for a yt-dlp update right now"
    )
    @commands.is_owner()
    async def ytdlp(self, ctx: commands.Context) -> None:
        updater = self.bot.ytdlp
        async with ctx.typing():
            before = updater.active_version
            new = await updater.update_if_available()
        if new:
            text = f"Updated yt-dlp {before} → {new}. The next download uses it."
        elif updater.last_error:
            text = f"Update check failed: {updater.last_error}. Still using {before}."
        elif not updater.enabled:
            text = f"Auto-update is turned off (YTDLP_AUTO_UPDATE). Using {before}."
        else:
            text = f"yt-dlp {before} ({updater.active_source}) is the newest {updater.channel} version."
        await ctx.send(truncate(text), ephemeral=True)


async def setup(bot: GeorgeBot) -> None:
    await bot.add_cog(Mp3(bot))
