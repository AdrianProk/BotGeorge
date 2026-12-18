from __future__ import annotations

import json
from datetime import UTC, datetime

import aiohttp
import discord
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from george.cogs.mp3 import deliver
from george.errors import UserFacingError
from george.services.dropbox import FOLDER, DropboxService, dropbox_arg, remote_name
from george.services.youtube import Mp3Result, plan_bitrate

MB = 1024 * 1024
STATE = web.AppKey("state", dict)


def test_plan_bitrate_without_link_upload_squeezes_into_discord():
    assert plan_bitrate(180, 10 * MB) == (192, False)
    assert plan_bitrate(15 * 60, 10 * MB) == (64, False)
    assert plan_bitrate(60 * 60, 10 * MB) is None


def test_plan_bitrate_with_link_upload_keeps_quality():
    link = 150 * MB
    assert plan_bitrate(180, 10 * MB, link) == (192, False)  # fits Discord at 192
    assert plan_bitrate(9 * 60, 10 * MB, link) == (128, False)  # 128 is still fine
    assert plan_bitrate(10 * 60, 10 * MB, link) == (192, True)  # would need 96 → link
    assert plan_bitrate(60 * 60, 10 * MB, link) == (192, True)  # 1 h: only as link
    assert plan_bitrate(3 * 60 * 60, 10 * MB, link) == (96, True)  # 3 h: link at 96
    assert plan_bitrate(20 * 60 * 60, 10 * MB, link) is None


def test_dropbox_arg_is_ascii_only():
    arg = dropbox_arg({"path": "/George MP3/Café ☕ \x7f.mp3"})
    assert arg.isascii()
    assert json.loads(arg)["path"] == "/George MP3/Café ☕ \x7f.mp3"


def test_remote_name_is_sorted_by_time_and_stays_in_the_folder():
    now = datetime(2026, 12, 18, 15, 30, 5, tzinfo=UTC)
    assert remote_name("Song.mp3", now) == f"{FOLDER}/2026-12-18 153005 Song.mp3"
    assert remote_name("\x00..", now) == f"{FOLDER}/2026-12-18 153005 audio.mp3"


def fake_dropbox(**behaviour) -> web.Application:
    state = {
        "token_calls": 0,
        "uploads": {},
        "deleted": [],
        "files": [],
        **behaviour,
    }

    def bearer_ok(request: web.Request) -> bool:
        return request.headers.get("Authorization") == "Bearer tok"

    async def token(request: web.Request) -> web.Response:
        state["token_calls"] += 1
        form = await request.post()
        auth = aiohttp.BasicAuth.decode(request.headers["Authorization"])
        if form.get("refresh_token") != "refresh" or auth.login != "key":
            return web.json_response({"error": "invalid_grant"}, status=400)
        return web.json_response({"access_token": "tok", "expires_in": 14400})

    def upload_error() -> web.Response | None:
        if state.get("full"):
            return web.json_response({"error_summary": "path/insufficient_space/.."}, status=409)
        if state.get("upload_fails"):
            return web.Response(status=500, text="boom")
        if state.get("hiccups", 0) > 0:
            state["hiccups"] -= 1
            return web.Response(status=503, text="try later")
        return None

    async def upload(request: web.Request) -> web.Response:
        if not bearer_ok(request):
            return web.Response(status=401)
        if (error := upload_error()) is not None:
            return error
        arg = json.loads(request.headers["Dropbox-API-Arg"])
        state["uploads"][arg["path"]] = await request.read()
        return web.json_response({"path_lower": arg["path"].lower()})

    async def session_start(request: web.Request) -> web.Response:
        state["sessions"] = state.get("sessions", 0) + 1
        sid = f"s{state['sessions']}"
        state.setdefault("chunks", {})[sid] = [await request.read()]
        return web.json_response({"session_id": sid})

    async def session_append(request: web.Request) -> web.Response:
        if (error := upload_error()) is not None:
            return error
        cursor = json.loads(request.headers["Dropbox-API-Arg"])["cursor"]
        chunks = state["chunks"][cursor["session_id"]]
        if cursor["offset"] != sum(len(c) for c in chunks):
            return web.json_response({"error_summary": "incorrect_offset/"}, status=409)
        chunks.append(await request.read())
        return web.json_response(None)

    async def session_finish(request: web.Request) -> web.Response:
        arg = json.loads(request.headers["Dropbox-API-Arg"])
        chunks = state["chunks"][arg["cursor"]["session_id"]]
        chunks.append(await request.read())
        data = b"".join(chunks)
        assert len(data) == arg["cursor"]["offset"]
        path = arg["commit"]["path"]
        state["uploads"][path] = data
        return web.json_response({"path_lower": path.lower()})

    async def create_link(request: web.Request) -> web.Response:
        body = await request.json()
        if state.get("link_exists"):
            return web.json_response(
                {"error_summary": "shared_link_already_exists/..", "error": {}}, status=409
            )
        return web.json_response({"url": f"https://dropbox.test/s{body['path']}?dl=0"})

    async def list_links(request: web.Request) -> web.Response:
        body = await request.json()
        return web.json_response({"links": [{"url": f"https://dropbox.test/old{body['path']}"}]})

    async def list_folder(request: web.Request) -> web.Response:
        body = await request.json()
        if state.get("no_folder"):
            return web.json_response({"error_summary": "path/not_found/"}, status=409)
        if "cursor" in body:
            return web.json_response({"entries": state["files"][1:], "has_more": False})
        return web.json_response(
            {"entries": state["files"][:1], "has_more": len(state["files"]) > 1, "cursor": "c"}
        )

    async def delete_batch(request: web.Request) -> web.Response:
        body = await request.json()
        state["deleted"].extend(e["path"] for e in body["entries"])
        return web.json_response({".tag": "complete"})

    app = web.Application()
    app[STATE] = state
    app.router.add_post("/oauth2/token", token)
    app.router.add_post("/2/files/upload", upload)
    app.router.add_post("/2/files/upload_session/start", session_start)
    app.router.add_post("/2/files/upload_session/append_v2", session_append)
    app.router.add_post("/2/files/upload_session/finish", session_finish)
    app.router.add_post("/2/sharing/create_shared_link_with_settings", create_link)
    app.router.add_post("/2/sharing/list_shared_links", list_links)
    app.router.add_post("/2/files/list_folder", list_folder)
    app.router.add_post("/2/files/list_folder/continue", list_folder)
    app.router.add_post("/2/files/delete_batch", delete_batch)
    return app


@pytest.fixture
async def session():
    async with aiohttp.ClientSession() as s:
        yield s


def service(session, server, **kwargs) -> DropboxService:
    base = str(server.make_url("/"))
    return DropboxService(
        session,
        app_key="key",
        app_secret="secret",
        refresh_token=kwargs.pop("refresh_token", "refresh"),
        api_url=base,
        content_url=base,
        retry_pause_s=0,
        **kwargs,
    )


def file_entry(name: str, modified: str, tag: str = "file") -> dict:
    return {
        ".tag": tag,
        "name": name,
        "path_lower": f"{FOLDER}/{name}".lower(),
        "server_modified": modified,
    }


async def test_share_uploads_and_returns_link(session, tmp_path):
    song = tmp_path / "x.mp3"
    song.write_bytes(b"ID3" + b"x" * 1000)
    async with TestServer(fake_dropbox()) as server:
        dropbox = service(session, server)
        url = await dropbox.share(song, "Café Song.mp3")
        url2 = await dropbox.share(song, "Other.mp3")
        state = server.app[STATE]
    assert url.startswith("https://dropbox.test/s/george mp3/")
    assert url.endswith("café song.mp3?dl=0")
    assert url2.endswith("other.mp3?dl=0")
    assert [data for data in state["uploads"].values()] == [song.read_bytes()] * 2
    assert all(path.startswith(FOLDER + "/") for path in state["uploads"])
    assert state["token_calls"] == 1  # the access token is reused


async def test_big_file_is_uploaded_in_pieces(session, tmp_path, monkeypatch):
    monkeypatch.setattr("george.services.dropbox.CHUNK_BYTES", 1000)
    song = tmp_path / "x.mp3"
    song.write_bytes(bytes(range(256)) * 10)  # 2560 bytes → 3 pieces
    async with TestServer(fake_dropbox(hiccups=1)) as server:
        url = await service(session, server).share(song, "Long Mix.mp3")
        state = server.app[STATE]
    assert url.endswith("long mix.mp3?dl=0")
    assert list(state["uploads"].values()) == [song.read_bytes()]
    assert [len(c) for c in state["chunks"]["s1"]] == [0, 1000, 1000, 560, 0]


async def test_full_dropbox_gets_its_own_message(session, tmp_path):
    song = tmp_path / "x.mp3"
    song.write_bytes(b"ID3")
    async with TestServer(fake_dropbox(full=True)) as server:
        with pytest.raises(UserFacingError, match="full") as info:
            await service(session, server).share(song, "Song.mp3")
    assert info.value.notify_owner


async def test_existing_link_is_reused(session, tmp_path):
    song = tmp_path / "x.mp3"
    song.write_bytes(b"ID3")
    async with TestServer(fake_dropbox(link_exists=True)) as server:
        url = await service(session, server).share(song, "Song.mp3")
    assert url.startswith("https://dropbox.test/old/george mp3/")


@pytest.mark.parametrize("behaviour", [{"upload_fails": True}, {}])
async def test_failures_become_a_message_for_the_user(session, tmp_path, behaviour):
    song = tmp_path / "x.mp3"
    song.write_bytes(b"ID3")
    async with TestServer(fake_dropbox(**behaviour)) as server:
        refresh = "refresh" if behaviour else "wrong"  # {} → bad refresh token
        dropbox = service(session, server, refresh_token=refresh)
        with pytest.raises(UserFacingError) as info:
            await dropbox.share(song, "Song.mp3")
    assert info.value.notify_owner
    assert "Dropbox" in str(info.value)


async def test_cleanup_deletes_only_old_mp3s(session):
    files = [
        file_entry("old.mp3", "2026-12-01T10:00:00Z"),
        file_entry("new.mp3", "2026-12-17T10:00:00Z"),
        file_entry("old notes.txt", "2026-12-01T10:00:00Z"),
        file_entry("sub", "2026-12-01T10:00:00Z", tag="folder"),
        file_entry("OLD2.MP3", "2026-11-01T10:00:00Z"),
    ]
    async with TestServer(fake_dropbox(files=files)) as server:
        dropbox = service(session, server, keep_days=7)
        deleted = await dropbox.cleanup(now=datetime(2026, 12, 18, tzinfo=UTC))
        state = server.app[STATE]
    assert deleted == 2
    assert state["deleted"] == [f"{FOLDER}/old.mp3".lower(), f"{FOLDER}/old2.mp3".lower()]


async def test_cleanup_without_folder_does_nothing(session):
    async with TestServer(fake_dropbox(no_folder=True)) as server:
        assert await service(session, server).cleanup() == 0


# -- deliver: file or link --------------------------------------------------------


class FakeDropbox:
    keep_days = 7
    max_upload_bytes = 150 * MB

    def __init__(self):
        self.shared = []

    async def share(self, path, filename):
        self.shared.append(filename)
        return "https://dropbox.test/song"


def result(tmp_path, size: int) -> Mp3Result:
    path = tmp_path / "abc.mp3"
    path.write_bytes(b"x" * 10)
    return Mp3Result(path, "Song.mp3", "Song", 600, 192, "test", size_bytes=size)


async def test_small_mp3_is_attached(tmp_path):
    sent = []

    async def send(text, **kwargs):
        sent.append((text, kwargs))

    dropbox = FakeDropbox()
    await deliver(send, result(tmp_path, 5 * MB), 10 * MB, dropbox)
    assert "file" in sent[0][1]
    assert dropbox.shared == []


async def test_big_mp3_is_shared_as_link(tmp_path):
    sent = []

    async def send(text, **kwargs):
        sent.append((text, kwargs))

    dropbox = FakeDropbox()
    await deliver(send, result(tmp_path, 14 * MB), 10 * MB, dropbox)
    assert dropbox.shared == ["Song.mp3"]
    assert "https://dropbox.test/song" in sent[0][0]
    assert "14.0 MB" in sent[0][0]
    assert "7 days" in sent[0][0]
    assert "file" not in sent[0][1]


async def test_discord_413_falls_back_to_link(tmp_path):
    sent = []

    class TooBig:
        status = 413
        reason = "Payload Too Large"

    async def send(text, **kwargs):
        if "file" in kwargs:
            raise discord.HTTPException(TooBig(), "Request entity too large")
        sent.append(text)

    dropbox = FakeDropbox()
    await deliver(send, result(tmp_path, 9 * MB), 10 * MB, dropbox)
    assert dropbox.shared == ["Song.mp3"]
    assert "https://dropbox.test/song" in sent[0]


# -- one-time setup helper ----------------------------------------------------------


def test_setup_writes_keys_into_env(tmp_path):
    from george.dropbox_setup import set_env_values

    env = tmp_path / ".env"
    env.write_text("DISCORD_TOKEN=abc\nDROPBOX_APP_KEY=\n# comment\n", encoding="utf-8")
    set_env_values(env, {"DROPBOX_APP_KEY": "k", "DROPBOX_REFRESH_TOKEN": "r"})
    assert env.read_text(encoding="utf-8") == (
        "DISCORD_TOKEN=abc\nDROPBOX_APP_KEY=k\n# comment\nDROPBOX_REFRESH_TOKEN=r\n"
    )


def test_setup_exchanges_code_for_refresh_token(monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs

    from george.dropbox_setup import authorize_url, exchange_code

    assert "token_access_type=offline" in authorize_url("key")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1")
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            seen["form"] = parse_qs(self.rfile.read(length).decode())
            seen["auth"] = self.headers["Authorization"]
            body = json.dumps({"refresh_token": "long-lived"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/oauth2/token"
        assert exchange_code("key", "secret", "the-code", token_url=url) == "long-lived"
    finally:
        server.server_close()
    assert seen["form"]["code"] == ["the-code"]
    assert aiohttp.BasicAuth.decode(seen["auth"]) == aiohttp.BasicAuth("key", "secret")


async def test_expired_interaction_answers_in_the_channel(tmp_path):
    from george.cogs.mp3 import with_channel_fallback

    class Expired:
        status = 401
        reason = "Unauthorized"

    async def followup(content=None, **kwargs):
        raise discord.HTTPException(Expired(), "Invalid Webhook Token")

    class Channel:
        def __init__(self):
            self.sent = []

        async def send(self, content, **kwargs):
            self.sent.append((content, kwargs))

    class User:
        mention = "<@42>"

    channel = Channel()
    send = with_channel_fallback(followup, channel, User())
    song = tmp_path / "a.mp3"
    song.write_bytes(b"ID3")
    await send("Here is your Mp3 :)", file=discord.File(song), ephemeral=False)
    content, kwargs = channel.sent[0]
    assert content == "<@42> Here is your Mp3 :)"
    assert "file" in kwargs and "ephemeral" not in kwargs
