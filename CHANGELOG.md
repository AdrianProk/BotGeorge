# Changelog

## 1.6.0 – no length limit for MP3s

### Changed
- `$mp3` has no length limit any more (`MP3_MAX_DURATION_S` now defaults to `0` = none).
  With Dropbox, long mixes are uploaded in 32 MB pieces, so files over 150 MB work too.
- `MP3_JOB_TIMEOUT_S` now means "no progress for this long": long videos can take as
  long as they need, stuck ones are still stopped.
- Temporary MP3 files are kept in `data/tmp/` instead of `/tmp` (RAM on Debian 13).
- Old Dropbox uploads are cleaned up before a new upload, and a full Dropbox gets its
  own message. Upload pieces are retried on network hiccups.

### Fixed
- Slash commands and right-click menus that take longer than Discord's 15 minutes now
  answer in the channel instead of failing.

## 1.5.0 – big MP3s via Dropbox

### Added
- MP3s that don't fit into Discord's upload limit are uploaded to Dropbox and sent as a
  link, at full quality (192 kbps). Songs that fit into Discord at 128 kbps or better
  are still sent as files. Optional: set `DROPBOX_APP_KEY`, `DROPBOX_APP_SECRET` and
  `DROPBOX_REFRESH_TOKEN` (`python -m george.dropbox_setup` gets them and saves them).
- Uploads live in George's own app folder and are deleted after `DROPBOX_KEEP_DAYS`
  (default 7). If Discord refuses a file as too big, the link is used instead.

## 1.4.0 – owner-only logs command

### Added
- `/logs` / `$logs [lines] [level] [search]`: George's recent log lines for bot owners.
  Owner check inside the bot; private answer (ephemeral / DM); reads only an in-memory
  buffer of the last 2000 lines (no files, no shell); tokens, keys, Discord
  webhook/interaction URLs, configured secrets and the home folder are redacted; every
  use is logged and reported; `LOGS_COMMAND=false` turns it off.

## 1.3.1 – fewer failed MP3 downloads

### Fixed
- YouTube often answers a download with HTTP 403 or drops the connection, and a second
  try works. `$mp3` now retries such temporary errors itself (up to 3 attempts, 2 s and
  5 s apart, with freshly extracted URLs and partial files removed), instead of failing.
  Errors a retry can't fix (private, age-restricted, region-blocked, ...) are reported
  right away. Every failed attempt is logged with yt-dlp's real error message.

## 1.3.0 – right-click menu, replies, animated ASCII

### Added
- Right-click menu (Apps) on messages: Convert to MP3, Make QR code, Make ASCII art,
  ASCII art to picture; on people: ASCII avatar.
- `$mp3` and `$qr` also work as a reply to a message (link / text taken from it);
  `$asciiimage` also reads a code block from the replied message.
- `$ascii @person` turns an avatar into ASCII art.
- Animated GIFs/WebPs (and animated avatars) become animated ASCII art: a `.txt` with
  all frames plus an animated GIF; `$asciiimage` turns such a `.txt` back into a GIF.

### Changed
- Errors in right-click commands show the same clear messages as normal commands.
- Text-style ASCII rendering is much faster (each character is drawn once and reused).

## 1.2.0 – ASCII art

### Added
- `$ascii`: picture → ASCII art `.txt` (width 20–300, optional invert); works with an
  attachment or as a reply to a message with a picture.
- `$asciiimage` (`$fromascii`): ASCII art `.txt` → black-and-white picture, styles
  `smooth`, `blocks` and `text`; understands ASCII art made elsewhere (other characters,
  Unicode blocks, Discord code blocks, Windows line endings).

### Fixed
- Memes: without Reddit OAuth, posts now come from meme-api.com (Reddit blocks anonymous
  requests). Ported from the `$Meme fix` on main.
- ffmpeg is found via `FFMPEG_PATH` and in the winget install folder on Windows.
- Database backups no longer fail when a command reads content at the same moment.

## 1.1.0 – automatic yt-dlp updates

### Added
- George keeps yt-dlp up to date while running: checks PyPI on start, every 6 hours
  and right after an "outdated" error; installs into `data/yt-dlp/` after a SHA-256
  check and a test import; no restart needed. Failed downloads are retried once
  after an update.
- `$ytdlp` (owners) checks for an update now; `$version` shows which yt-dlp is used.
- Settings `YTDLP_AUTO_UPDATE`, `YTDLP_UPDATE_INTERVAL_H`, `YTDLP_CHANNEL`, `MP3_JOB_TIMEOUT_S`.

### Changed
- Each MP3 conversion runs in its own process (picks up yt-dlp updates
  immediately; hanging downloads are killed after `MP3_JOB_TIMEOUT_S`).

## 1.0.0 – production-ready refactor

### Changed
- The bot is now the `george` package in `src/george` (start with `uv run george`,
  `python -m george`, `python George.py` or Docker).
- Every command is also a slash command. Old `$` spellings keep working (case-insensitive).
- `$CreateQR` is now `$qr` (the old name still works as an alias).
- Content is stored in SQLite (`data/george.db`) instead of `data/Data.json`; an old
  `Data.json` placed in `data/` is imported automatically on start.
- Configuration moved to environment variables / `.env` (`data/token.json` still works for now).
- Help text is generated from the commands instead of being stored in the data file.

### Added
- `$content list` / `$content remove` for moderation, `$version`.
- Author and origin server are recorded for every new entry; duplicates are rejected.
- Optional owner log channel, daily database backups, Docker health check.
- Docker image for amd64/arm64, compose file, update scripts, systemd unit.
- Tests, ruff, GitHub Actions CI, Dependabot (daily yt-dlp checks).

### Fixed
- Users could make George ping `@everyone` or roles through stored text.
- Concurrent `$qr`, `$meme` and `$mp3` requests could send someone else's file.
- A corrupt `Data.json` could wipe all stored content.
- `$mp3` downloaded entire playlists and had no length/size limit.
- NSFW Reddit posts could be posted in normal channels.
- Meme downloads had no timeout or size limit and could recurse endlessly.
- Paths depended on the folder the bot was started from.
