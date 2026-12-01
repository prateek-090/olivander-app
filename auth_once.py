"""One-time local Google OAuth login. Produces token.json and GOOGLE_TOKEN_JSON for Render.

Usage:  .venv/bin/python auth_once.py
"""
import json
import os
import re
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

import config

# Google returns coursework.me.readonly under its alias student-submissions.me.readonly; accept that.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

ROOT = config.BASE_DIR
CREDS = ROOT / "credentials.json"
TOKEN = ROOT / "token.json"
ENV = ROOT / ".env"


def write_env_value(key: str, value: str) -> None:
    text = ENV.read_text() if ENV.exists() else ""
    line = f"{key}='{value}'"
    pattern = re.compile(rf"^{re.escape(key)}=.*$", re.M)
    text = pattern.sub(lambda _: line, text) if pattern.search(text) else text.rstrip("\n") + f"\n{line}\n"
    ENV.write_text(text)


def main() -> None:
    if not CREDS.exists():
        raise SystemExit(f"Missing {CREDS}. Download the Desktop OAuth client JSON from Google Cloud.")
    flow = InstalledAppFlow.from_client_secrets_file(str(CREDS), config.GOOGLE_SCOPES)
    hint = {"login_hint": os.environ["GOOGLE_LOGIN_HINT"]} if os.environ.get("GOOGLE_LOGIN_HINT") else {}
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline", **hint,
                                  authorization_prompt_message="\nOpening browser for Google login:\n{url}\n")
    if not creds.refresh_token:
        raise SystemExit("No refresh_token returned. Remove the app at myaccount.google.com/permissions and retry.")
    token_json = json.dumps(json.loads(creds.to_json()), separators=(",", ":"))
    TOKEN.write_text(token_json)
    write_env_value("GOOGLE_TOKEN_JSON", token_json)
    print("\n✅ Saved token.json and wrote GOOGLE_TOKEN_JSON into .env (run ./deploy.sh to send it to Render)")


if __name__ == "__main__":
    main()
