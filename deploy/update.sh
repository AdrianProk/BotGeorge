#!/bin/sh
# Update George on this machine: get the newest code from GitHub and restart him.
# Works for both ways of running him and finds out by itself which one is used:
#   - Docker (compose.yaml):      rebuilds the image here and restarts the container
#   - systemd (george.service):   uv sync --no-dev, then systemctl restart george
#
# Run it from anywhere:   /path/to/BotGeorge/deploy/update.sh
# Docker with the image from ghcr.io instead of building here:   deploy/update.sh --pull
# Schedule it, e.g. daily with cron (crontab -e):
#   23 5 * * * /path/to/BotGeorge/deploy/update.sh >> /path/to/BotGeorge/data/update.log 2>&1
set -eu
cd "$(dirname "$0")/.."

say() { printf '\n==> %s\n' "$*"; }

# Run commands as the owner of the folder (with systemd that's the "george" user),
# so git doesn't complain about ownership and new files keep the right owner.
owner=$(stat -c %U .)
as_owner() {
    if [ "$(id -un)" = "$owner" ]; then "$@"; else sudo -u "$owner" -H "$@"; fi
}
root() {
    if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi
}

say "Getting the newest code ($(as_owner git rev-parse --abbrev-ref HEAD))"
old=$(as_owner git rev-parse HEAD)
as_owner git pull --ff-only
new=$(as_owner git rev-parse HEAD)
if [ "$old" = "$new" ]; then
    echo "Already up to date."
else
    as_owner git log --oneline "$old..$new"
fi

docker_cmd=""
if command -v docker >/dev/null 2>&1; then
    if docker info >/dev/null 2>&1; then docker_cmd="docker"; else docker_cmd="root docker"; fi
fi

if [ -n "$docker_cmd" ] && [ -n "$($docker_cmd compose ps -aq george 2>/dev/null)" ]; then
    if [ "${1:-}" = "--pull" ]; then
        say "Pulling the image from ghcr.io and restarting"
        $docker_cmd compose pull
        $docker_cmd compose up -d
    else
        say "Rebuilding the image and restarting (takes a few minutes)"
        $docker_cmd compose up -d --build
    fi
    $docker_cmd image prune -f
    say "Done. Logs: docker compose logs -f"
elif systemctl cat george.service >/dev/null 2>&1; then
    uv=$(command -v uv || true)
    [ -z "$uv" ] && [ -x "$HOME/.local/bin/uv" ] && uv="$HOME/.local/bin/uv"
    [ -z "$uv" ] && { echo "uv not found. Install it or put it on PATH." >&2; exit 1; }
    if ! as_owner test -x "$uv"; then
        echo "User '$owner' can't run $uv. Copy it somewhere shared, e.g.:" >&2
        echo "  sudo cp $uv /usr/local/bin/uv" >&2
        exit 1
    fi
    say "Updating Python packages"
    as_owner "$uv" sync --no-dev
    say "Restarting george.service"
    root systemctl restart george
    root systemctl --no-pager status george | head -n 5
    say "Done. Logs: journalctl -u george -f"
else
    echo "Found neither a George Docker container nor george.service." >&2
    echo "Start him once with 'docker compose up -d --build' or set up deploy/george.service." >&2
    exit 1
fi
