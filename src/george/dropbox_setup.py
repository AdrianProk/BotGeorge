"""One-time Dropbox setup: get the refresh token George needs for DROPBOX_REFRESH_TOKEN.

1. https://www.dropbox.com/developers/apps → Create app → Scoped access → App folder.
2. Tab "Permissions": tick files.metadata.read, files.content.write,
   files.content.read and sharing.write, then "Submit".
3. Tab "Settings": keep App key and App secret at hand.
4. In the bot folder run `uv run python -m george.dropbox_setup` (with systemd:
   `sudo -u george .venv/bin/python -m george.dropbox_setup`) and follow the steps.
   It saves the keys in .env.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

AUTHORIZE_URL = "https://www.dropbox.com/oauth2/authorize"
TOKEN_URL = "https://api.dropboxapi.com/oauth2/token"


def authorize_url(app_key: str) -> str:
    query = urllib.parse.urlencode(
        {"client_id": app_key, "response_type": "code", "token_access_type": "offline"}
    )
    return f"{AUTHORIZE_URL}?{query}"


def exchange_code(app_key: str, app_secret: str, code: str, token_url: str = TOKEN_URL) -> str:
    """Trade the code from the Dropbox page for a long-lived refresh token."""
    body = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code}).encode()
    request = urllib.request.Request(token_url, data=body, method="POST")
    basic = base64.b64encode(f"{app_key}:{app_secret}".encode()).decode()
    request.add_header("Authorization", f"Basic {basic}")
    with urllib.request.urlopen(request, timeout=30) as resp:
        payload = json.load(resp)
    token = payload.get("refresh_token")
    if not token:
        raise RuntimeError(f"Dropbox sent no refresh token: {payload}")
    return token


def set_env_values(path: Path, values: dict[str, str]) -> None:
    """Set `KEY=value` lines in a .env file: replace existing ones, append the rest."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    todo = dict(values)
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if "=" in line and key in todo:
            lines[i] = f"{key}={todo.pop(key)}"
    lines.extend(f"{key}={value}" for key, value in todo.items())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    from dotenv import find_dotenv, load_dotenv

    env_file = find_dotenv(usecwd=True)
    load_dotenv(env_file)

    app_key = os.environ.get("DROPBOX_APP_KEY") or input("App key: ").strip()
    app_secret = os.environ.get("DROPBOX_APP_SECRET") or input("App secret: ").strip()
    if not app_key or not app_secret:
        print("App key and App secret are needed (Dropbox App Console → Settings).")
        return 1

    print("\n1. Open this link, log in to Dropbox and click 'Allow':\n")
    print("   " + authorize_url(app_key))
    code = input("\n2. Paste the code Dropbox shows you: ").strip()
    try:
        token = exchange_code(app_key, app_secret, code)
    except (urllib.error.URLError, RuntimeError, ValueError) as exc:
        detail = (
            exc.read().decode(errors="replace") if isinstance(exc, urllib.error.HTTPError) else exc
        )
        print(f"\nThat didn't work: {detail}")
        print("Codes only work once and for a few minutes. Run this again for a new one.")
        return 1

    values = {
        "DROPBOX_APP_KEY": app_key,
        "DROPBOX_APP_SECRET": app_secret,
        "DROPBOX_REFRESH_TOKEN": token,
    }
    answer = input(f"\n3. Save this in {env_file}? [Y/n] ") if env_file else "n"
    if answer.strip().lower() in {"", "y", "yes", "j", "ja"}:
        set_env_values(Path(env_file), values)
        print("Saved. Restart George (sudo systemctl restart george) and you're done.")
    else:
        print("\n3. Put these lines into .env and restart George:\n")
        for key, value in values.items():
            print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
