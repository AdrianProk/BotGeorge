# BotGeorge

George, the creepy gargoyle: a private Discord bot written in Python with
[discord.py](https://discordpy.readthedocs.io/). He posts memes, makes QR codes,
turns YouTube links into MP3s, and remembers prompts, compliments and swears that
people teach him.

It runs the same way on Windows, macOS, Linux and a Raspberry Pi, either in Docker
(recommended) or with plain Python.

---

## Commands

Every command works with the `$` prefix **and** as a slash command (`/meme`).
Prefix commands ignore upper/lower case, so the old spellings (`$Meme`, `$Mp3`,
`$CreateQR`, `$addPrompt`, …) still work.

| Command | What it does |
|---|---|
| `$hello` | Says hello |
| `$name` | George introduces himself |
| `$help` | Lists all commands |
| `$meme` | A random meme from Reddit (NSFW posts only in NSFW channels) |
| `$qr <text>` | QR code from text or a link (alias: `$createqr`). Or reply to a message with `$qr`. |
| `$ascii [@person] [width] [invert]` + image | Turns a picture, or someone's avatar, into ASCII art (.txt). Attach the image, reply to a message with one, or mention a person. Width 20–300 characters (default 100). Animated GIFs become animated ASCII art. |
| `$asciiimage [smooth\|blocks\|text] [invert]` + .txt | Turns an ASCII art .txt (or a code block you reply to) back into a black-and-white picture, or a GIF for animations (alias: `$fromascii`). |
| `$mp3 <YouTube link>` | MP3 of a single YouTube video, no length limit. Or reply to a message with a link. Too big for Discord? Then a Dropbox link (see [Big MP3s](#big-mp3s-dropbox)). |
| `$prompt` / `$compliment` / `$random` / `$fuckyou` | A random art prompt / compliment / random line / swear |
| `$addprompt <text>` / `$addcompliment` / `$addrandom` / `$addswear` | Teach George something new |
| `$content list <category> [page]` | Show what George has learned, with `#id`s |
| `$content remove <id>` | Remove an entry (see [Moderation](#moderation)) |
| `$version` | Bot, yt-dlp and ffmpeg versions |
| `$ytdlp` | Owners only: check for a yt-dlp update now |
| `$logs [lines] [level] [search]` | Owners only: recent log lines, sent privately with secrets removed (see [Logs](#logs)) |

What people teach George is **shared between all servers** he's in.

### Right-click menu

Right-click (on phones: long-press) a message → **Apps**:

| Entry | What it does |
|---|---|
| **Convert to MP3** | MP3 of the YouTube link in that message |
| **Make QR code** | QR code of the message text (or of its attachment / the message link) |
| **Make ASCII art** | ASCII art of the picture in that message |
| **ASCII art to picture** | Picture from the .txt or code block in that message |

Right-click a **person** → **Apps** → **ASCII avatar** turns their avatar into ASCII art.

---

## 1. Create the Discord application (once)

1. Open the [Discord Developer Portal](https://discord.com/developers/applications), click **New Application**, then go to **Bot**.
2. Click **Reset Token** and copy the token. You'll need it for `.env`.
3. Under **Privileged Gateway Intents**, enable **Message Content Intent**. The `$` commands need it.
4. Turn **Public Bot** off, so only you can add George to servers.
5. Invite the bot. Replace `YOUR_APP_ID` with the *Application ID* from **General Information**:
   ```
   https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&scope=bot+applications.commands&permissions=2147601408
   ```
   (permissions: View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Use Application Commands)

## 2. Configure

```bash
git clone https://github.com/AdrianProk/BotGeorge.git
cd BotGeorge
cp .env.example .env        # Windows: copy .env.example .env
```

Open `.env` and set at least `DISCORD_TOKEN`. Recommended extras:

| Variable | Why |
|---|---|
| `OWNER_IDS` | Your Discord user ID. Owners can remove any entry. |
| `GUILD_IDS` | Your server IDs. Slash commands then show up instantly. |
| `OWNER_LOG_CHANNEL_ID` | A private channel where George reports new entries, removals and errors. |
| `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET` | Optional. Without them memes come from meme-api.com, because Reddit blocks anonymous requests. With them George reads Reddit directly ([create a "script" app](https://www.reddit.com/prefs/apps)). |

All options with explanations are in [`.env.example`](.env.example).
(To copy IDs, enable *Developer Mode* in Discord: Settings → Advanced.)

## 3a. Run with Docker (recommended)

You only need [Docker](https://docs.docker.com/get-docker/). ffmpeg and Deno are inside the image.

```bash
docker compose up -d --build   # first start (builds the image locally)
docker compose logs -f         # watch the logs, Ctrl+C to stop watching
docker compose down            # stop the bot
```

The image is built on your machine; GitHub Actions only runs the tests and
doesn't publish an image. It builds on x86 PCs/servers and on ARM (Raspberry Pi 4/5).

## 3b. Run without Docker

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), **ffmpeg** and **[Deno](https://deno.com)** (yt-dlp needs Deno for YouTube):
   - Windows: `winget install astral-sh.uv Gyan.FFmpeg DenoLand.Deno`
   - macOS: `brew install uv ffmpeg deno`
   - Debian/Ubuntu: `sudo apt install ffmpeg`, then install uv and Deno with their install scripts
2. In the project folder:
   ```bash
   uv sync --no-dev
   uv run george          # or: python George.py (inside the uv environment)
   ```

George tells you at startup if ffmpeg or Deno is missing. Without ffmpeg, only
`$mp3` is turned off. For an always-on Linux service there's a systemd unit in
[`deploy/george.service`](deploy/george.service).

---

## ASCII art

- `$ascii` turns a picture into a `.txt` of characters from light to dark (` .:-=+*#%@`).
  It's meant to be read as dark text on a light background, like in Notepad. Use `invert`
  (`$ascii 80 true`) for art that looks right as light text in Discord's dark theme.
  Small results are also shown directly in the chat.
- `$asciiimage` turns such a `.txt` back into a picture. It also works with ASCII art from
  anywhere else: George measures how much "ink" every character has. Styles:
  - `smooth` (default): gray levels, smoothly scaled up, closest to the original picture
  - `blocks`: the same as sharp pixel blocks
  - `text`: the characters themselves, drawn in a monospace font
- Tip: reply to George's `.txt` with `$asciiimage` to get the picture back.
- `$ascii @person` uses someone's avatar. Animated avatars and GIFs become **animated ASCII
  art**: George sends a `.txt` with all frames (each starting with a line like
  `=== frame 2/12, 80 ms ===`) plus an animated GIF of it. `$asciiimage` turns such a
  `.txt` back into an animated GIF. Long animations are reduced to 50 frames.

Everything is black and white for now.

## Data, backups and moving to another machine

Everything George stores lives in the **`data/`** folder:

```
data/
├── george.db        # all learned content (SQLite)
├── backups/         # daily copies of the database (last 7 kept)
├── yt-dlp/          # auto-updated yt-dlp versions (safe to delete)
├── logs/            # log files (when not running in Docker)
└── heartbeat        # used by the Docker health check
```

To move George to another computer, copy **`.env`** and **`data/`**, then start it there.
To restore a backup, stop the bot and copy a file from `data/backups/` over `data/george.db`.

## Big MP3s (Dropbox)

Discord only takes files up to 10 MB (more on boosted servers). At 192 kbps that's
about 6½ minutes of music. Without Dropbox, George lowers the quality for longer
songs (down to 64 kbps), and anything over ~19 minutes can't be sent. With Dropbox set up:

- As long as a song fits into Discord at 128 kbps or better, it's sent as a file.
- Anything longer is converted at 192 kbps, uploaded to George's own Dropbox folder
  (`Apps/<your app>/George MP3`) and sent as a download link. There's no length
  limit: an hour is about 86 MB, files are uploaded in 32 MB pieces, and only a single
  MP3 bigger than 1.8 GB (~19 hours) gets a lower bitrate so it fits a free Dropbox.
- Uploads are deleted after `DROPBOX_KEEP_DAYS` (default 7), then the link stops
  working. George never touches anything outside that folder.

Setup (once, about 5 minutes):

1. Open the [Dropbox App Console](https://www.dropbox.com/developers/apps) →
   **Create app** → **Scoped access** → **App folder** → any name, e.g. `GeorgeBot`.
2. Tab **Permissions**: tick `files.metadata.read`, `files.content.write`,
   `files.content.read` and `sharing.write`, then **Submit**.
3. Tab **Settings**: you'll need the **App key** and **App secret**.
4. In the bot folder run the setup and follow it. It saves the keys in `.env`:
   ```bash
   uv run python -m george.dropbox_setup
   # systemd setup in /opt/BotGeorge:
   sudo -u george .venv/bin/python -m george.dropbox_setup
   ```
5. Restart George. The log says `Dropbox is set up` when it worked.

Good to know:
- Long videos simply take longer: a job is only stopped when it makes no progress for
  `MP3_JOB_TIMEOUT_S` (default 10 minutes), not after a fixed time.
- Temporary files go to `data/tmp/` on disk (not `/tmp`, which is RAM on Debian 13).
- Slash commands and right-click menus can only answer for 15 minutes. If a long mix
  takes longer, George answers in the channel and mentions the person instead.
- Want a limit after all? Set `MP3_MAX_DURATION_S` (seconds, `0` = no limit).

## Keeping yt-dlp up to date (automatic)

YouTube changes things regularly, and then older yt-dlp versions can't download
anything until a fixed release comes out. So George updates yt-dlp **by himself,
while running**:

- He checks PyPI **on start, every 6 hours** (`YTDLP_UPDATE_INTERVAL_H`), and
  **right after a download fails** with a "YouTube changed something" error.
- A new version is downloaded into `data/yt-dlp/`, checked against PyPI's
  SHA-256, and test-imported. Only then does George switch to it.
- Every `$mp3` runs yt-dlp in its own short-lived process, so the **next download
  uses the new version, without a restart**. A download that failed because yt-dlp
  was outdated is retried once after the update.
- If an update fails, George keeps using the current version. If the bundled
  version (from the image) is newer, that one is used.

Useful extras:
- `$version` shows the yt-dlp version in use and whether it's `bundled` or `auto-updated`.
- `$ytdlp` (owners only) checks for an update right now.
- With `OWNER_LOG_CHANNEL_ID` set, George posts every update there.
- `YTDLP_CHANNEL=nightly` gets fixes sooner (daily builds). `YTDLP_AUTO_UPDATE=false` turns it off.

## Updating George himself

- **Linux/macOS:** `deploy/update.sh` pulls the newest code from GitHub and restarts
  George. It finds out by itself how he runs: with Docker it rebuilds the image, with
  `george.service` it runs `uv sync --no-dev` and restarts the service. You can
  schedule it, e.g. daily with cron (instructions inside).
- **Windows (Docker):** `deploy\update.ps1` does the same with Docker.

Dependabot also opens a pull request for every new yt-dlp release, so the version
bundled with George (uv.lock) keeps up too.

## Upgrading from the old version (George.py + Data.json)

The old `data/Data.json` and `data/token.json` are no longer in the repository.
Before you `git pull`:

1. **Copy `data/Data.json` somewhere safe.** It contains everything people taught George.
2. `git pull` (if git complains about local changes to `data/Data.json`, run `git checkout -- data/Data.json` *after* making the copy).
3. Put your copy back into `data/Data.json`. On the next start George imports it into the
   database and renames it to `Data.json.imported`.
4. Move the token from `data/token.json` into `DISCORD_TOKEN` in `.env`
   (`data/token.json` still works for now, with a warning).

---

## Logs

`/logs` (or `$logs`) shows George's recent log lines, for example to see why an MP3 failed:

```
/logs                       last 50 lines
/logs lines:200 level:warning
$logs 100 info mp3          last 100 lines that contain "mp3"
```

It's built to be safe to have:
- **Only bot owners** (`OWNER_IDS`, or the owner of the Discord application) can use it.
  George checks this himself, so server roles or permissions can't get around it. `/logs` is
  also hidden from normal members in the slash command menu, and it isn't listed in `$help`.
- **Only you see the answer.** `/logs` replies with a message only you can see, and `$logs`
  sends a DM (in the channel George only says "I sent you the logs as a DM").
- **It can't read files or run anything.** It only shows the last 2000 lines George keeps in
  memory, so it works the same in Docker, and there's no way to point it at `.env` or any other file.
- **Secrets are removed:** the bot token and Reddit secret from `.env`, anything that looks like a
  Discord token, `Bearer` keys, `token=` / `password=` / `client_secret` values, Discord
  webhook/interaction links, passwords in URLs, and your home folder path (which contains your
  user name on Windows).
- **Every use is logged** and reported in the owner log channel.
- `LOGS_COMMAND=false` in `.env` removes the command completely.

Redaction only catches known patterns, so treat the output as private anyway.

## Moderation

Because content is shared between servers, removing an entry removes it everywhere.
`$content remove <id>` is allowed for:

- **bot owners** (`OWNER_IDS`): any entry
- **the person who added it**: their own entries
- **server moderators** (*Manage Messages*): entries that were added from their server

Mentions in stored text never ping anyone (`@everyone` is harmless).

## Development

```bash
uv sync                      # installs dev tools too
uv run pytest                # tests
uv run ruff check .          # lint
uv run ruff format .         # format
```

```
src/george/
├── __main__.py      # entry point (signals, startup checks)
├── bot.py           # GeorgeBot: setup, error handling, backups, heartbeat
├── config.py        # settings from environment / .env
├── cogs/            # Discord commands (basic, content, meme, qr, mp3)
├── services/        # Reddit, QR, YouTube; yt-dlp runs in ytdlp_worker.py,
│                    #   updated by ytdlp_updater.py
├── storage/         # SQLite database + content repository
└── seed/content.json  # starting content for a fresh database
```

The refactor plan behind this structure is in [`docs/PRODUCTION_REFACTOR_PLAN.md`](docs/PRODUCTION_REFACTOR_PLAN.md).

## Security notice

- Never commit `.env`. It's in `.gitignore`.
- If a token ever ends up in git, **reset it** in the Developer Portal right away.
  Deleting the file is not enough, because it stays in the git history.

## License

MIT
