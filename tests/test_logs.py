from __future__ import annotations

import logging
from types import SimpleNamespace

import discord
import pytest
from discord.ext import commands

from george.bot import GeorgeBot
from george.cogs.logs import Logs, render_logs
from george.config import load_settings
from george.errors import UserFacingError
from george.logbuffer import REDACTED, LogBuffer, Redactor

# A made-up token with the shape of a Discord bot token. It is put together at runtime
# so the source contains no token-shaped string (GitHub push protection rejects those).
FAKE_TOKEN = ".".join(
    ["MTIzNDU2Nzg5MDEy" + "MzQ1Njc4", "GaBc" + "De", "abcdefghijklmnop" + "qrstuvwxyz0123456789AB"]
)


# -- redaction ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        f"login with {FAKE_TOKEN} failed",
        "Authorization: Bearer abc.def-ghi_jkl012345",
        "POST https://discord.com/api/v10/interactions/123456789/aW50ZXJhY3Rpb246dG9rZW4/callback",
        "https://discord.com/api/webhooks/123456789/SuperSecretWebhookToken-123",
        "request ?access_token=xyz987654321&limit=5",
        '{"client_secret": "s3cr3t-value", "x": 1}',
        "password=hunter2hunter2",
        "https://user:pa55word@example.com/path",
    ],
)
def test_secrets_are_redacted(text):
    out = Redactor()(text)
    assert REDACTED in out
    for secret in (
        FAKE_TOKEN,
        "abc.def-ghi_jkl012345",
        "aW50ZXJhY3Rpb246dG9rZW4",
        "SuperSecretWebhookToken-123",
        "xyz987654321",
        "s3cr3t-value",
        "hunter2hunter2",
        "pa55word",
    ):
        assert secret not in out


def test_configured_secret_values_and_home_folder():
    redact = Redactor(["my-reddit-secret", None, "abc"], home=r"C:\Users\Adrian")
    out = redact(r"secret my-reddit-secret in C:\Users\Adrian\BotGeorge and C:/Users/Adrian/x")
    assert "my-reddit-secret" not in out
    assert "Adrian" not in out
    assert r"~\BotGeorge" in out and "~/x" in out
    assert Redactor(["abc"], home="")("abc") == "abc"  # too short to be treated as a secret


def test_normal_log_lines_stay_readable():
    line = (
        "Bot connected. MP3 job for https://www.youtube.com/watch?v=dQw4w9WgXcQ worked on attempt 2"
    )
    assert Redactor(home="/home/george")(line) == line


# -- buffer --------------------------------------------------------------------------------


def make_buffer(size: int = 5) -> tuple[LogBuffer, logging.Logger]:
    buffer = LogBuffer(size=size)
    logger = logging.getLogger("test.logs.buffer")
    logger.handlers = [buffer]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    return buffer, logger


def test_buffer_keeps_the_newest_lines_and_filters():
    buffer, logger = make_buffer()
    for i in range(8):
        logger.info("line %d", i)
    logger.warning("mp3 broke")
    assert [line.message for line in buffer.recent(limit=10)] == [
        "line 4",
        "line 5",
        "line 6",
        "line 7",
        "mp3 broke",
    ]
    assert [line.message for line in buffer.recent(limit=2)] == ["line 7", "mp3 broke"]
    assert [line.message for line in buffer.recent(limit=10, min_level=logging.WARNING)] == [
        "mp3 broke"
    ]
    assert [line.message for line in buffer.recent(limit=10, search="MP3")] == ["mp3 broke"]


def test_buffer_includes_tracebacks():
    buffer, logger = make_buffer()
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("it failed")
    assert "ValueError: boom" in buffer.recent(limit=1)[0].message


def test_render_logs_redacts_and_reports_empty():
    buffer, logger = make_buffer()
    logger.error("token %s leaked", FAKE_TOKEN)
    _header, text, count = render_logs(buffer, Redactor(), lines=50, level="info", search=None)
    assert count == 1 and FAKE_TOKEN not in text and REDACTED in text
    _, text, count = render_logs(buffer, Redactor(), lines=50, level="info", search="nothing")
    assert count == 0 and text == "(no matching log lines)"


# -- the command -------------------------------------------------------------------------------


class FakeUser:
    def __init__(self, user_id, dm_allowed=True):
        self.id = user_id
        self.dm_allowed = dm_allowed
        self.sent = []

    async def send(self, content=None, **kwargs):
        if not self.dm_allowed:
            raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "Cannot DM")
        self.sent.append((content, kwargs))

    def __str__(self):
        return f"user{self.id}"


class FakeCtx:
    def __init__(self, bot, author, *, interaction=False, guild=True):
        self.bot = bot
        self.author = author
        self.interaction = object() if interaction else None
        self.guild = object() if guild else None
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append((content, kwargs))


@pytest.fixture
async def cog(tmp_path):
    settings = load_settings(
        {
            "DISCORD_TOKEN": FAKE_TOKEN,
            "DATA_DIR": str(tmp_path),
            "OWNER_IDS": "1",
            "SYNC_COMMANDS": "0",
            "LOG_TO_FILE": "0",
            "YTDLP_AUTO_UPDATE": "0",
        }
    )
    bot = GeorgeBot(settings)
    buffer, logger = make_buffer(size=500)
    logger.warning("something with the bot token %s", FAKE_TOKEN)
    yield Logs(bot, buffer)
    await bot.close()


async def test_only_owners_pass_the_check(cog):
    check = cog.logs.checks[0]
    assert await check(FakeCtx(cog.bot, FakeUser(1)))
    with pytest.raises(commands.NotOwner):
        await check(FakeCtx(cog.bot, FakeUser(2)))


async def test_slash_answer_is_ephemeral_and_redacted(cog):
    ctx = FakeCtx(cog.bot, FakeUser(1), interaction=True)
    await cog.logs.callback(cog, ctx, lines=50, level="info", search=None)
    content, kwargs = ctx.sent[0]
    assert kwargs["ephemeral"] is True
    assert FAKE_TOKEN not in content and REDACTED in content


async def test_prefix_answer_goes_to_dm(cog):
    owner = FakeUser(1)
    ctx = FakeCtx(cog.bot, owner)
    await cog.logs.callback(cog, ctx, lines=50, level="warning", search=None)
    assert len(owner.sent) == 1 and "something with the bot token" in owner.sent[0][0]
    assert FAKE_TOKEN not in owner.sent[0][0]
    assert ctx.sent == [("I sent you the logs as a DM 📬", {})]  # nothing else in the channel


async def test_prefix_with_closed_dms_says_so(cog):
    ctx = FakeCtx(cog.bot, FakeUser(1, dm_allowed=False))
    with pytest.raises(UserFacingError, match="DM"):
        await cog.logs.callback(cog, ctx, lines=50, level="info", search=None)
    assert ctx.sent == []


async def test_long_output_is_sent_as_file(cog):
    for i in range(100):
        cog.buffer.emit(
            logging.makeLogRecord(
                {"msg": f"line {i} " + "x" * 50, "levelno": 20, "levelname": "INFO"}
            )
        )
    ctx = FakeCtx(cog.bot, FakeUser(1), interaction=True)
    await cog.logs.callback(cog, ctx, lines=500, level="info", search=None)
    _content, kwargs = ctx.sent[0]
    assert "file" in kwargs and kwargs["ephemeral"] is True
    assert kwargs["file"].filename.startswith("george-logs-")
