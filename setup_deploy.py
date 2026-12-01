"""Olivander one-command deploy wizard.

Run:  ./deploy.sh      (or .venv/bin/python setup_deploy.py)

It walks through everything and only asks you to paste keys / press Enter:
  0. (optional) rotate the Telegram bot token
  1. make sure the Google Drive API is enabled
  2. publish the Google OAuth app + re-login so the token never expires
  3. push the code to a public GitHub repo (no secrets in it); GitHub Actions builds the Docker image
  4. create / update the Render web service with all env vars and wait until it's live
  5. register the Telegram webhook + bot commands
  6. create the twice-a-day check jobs on cron-job.org (see POLL_SCHEDULE)
  7. trigger a first poll and say hi on Telegram
Safe to re-run: every step detects what is already done.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import webbrowser
from getpass import getpass
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".env"
SERVICE_NAME = "olivander"
REPO_NAME = "olivander-app"
# When Olivander checks Classroom, in India time: (hour, [minutes]). Each time gets two pings 5 minutes
# apart: the first wakes the sleeping free server, the second does the check. For every 10 minutes
# during term, use e.g. [(h, [0, 10, 20, 30, 40, 50]) for h in range(24)].
POLL_SCHEDULE = [("morning", 6, [0, 5]), ("evening", 18, [30, 35])]
# Keep the free server awake during these hours (India time) so replies are instant instead of a ~30 s
# wake-up. It pings /ping, which never touches the database. 7-23 ≈ 17 h/day ≈ 530 h/month (free: 750).
# Set to None to let the server sleep whenever it's idle.
KEEP_AWAKE_HOURS: tuple[int, int] | None = (7, 23)
LOCAL_ONLY_KEYS = {"RENDER_API_KEY", "CRONJOB_API_KEY", "BOT_PHOTO_HASH"}  # never uploaded to Render
RENDER = "https://api.render.com/v1"
CRONJOB = "https://api.cron-job.org"

B, G, Y, R, X = "\033[1m", "\033[32m", "\033[33m", "\033[31m", "\033[0m"
if os.name == "nt":
    os.system("")  # turns on colour codes in the Windows terminal


def image() -> str:
    """Docker image built by .github/workflows/image.yml under your own GitHub account."""
    owner = run(["gh", "api", "user", "-q", ".login"]).stdout.strip().lower()
    return f"ghcr.io/{owner}/{REPO_NAME}:latest"


# ------------------------------------------------------------------ helpers
def step(n, title):
    print(f"\n{B}━━ Step {n}: {title} ━━{X}")


def ok(msg):
    print(f"  {G}✔{X} {msg}")


def warn(msg):
    print(f"  {Y}!{X} {msg}")


def fail(msg):
    print(f"  {R}✘ {msg}{X}")


def pause(msg="Press Enter to continue…"):
    input(f"  {B}→ {msg}{X} ")


def yes(question, default=True) -> bool:
    ans = input(f"  {B}? {question} [{'Y/n' if default else 'y/N'}]{X} ").strip().lower()
    return default if not ans else ans.startswith("y")


def env() -> dict:
    return {k: (v or "") for k, v in dotenv_values(ENV).items()}


def set_env(key: str, value: str) -> None:
    text = ENV.read_text()
    line = f"{key}='{value}'" if re.search(r"[\s#\"{}]", value) else f"{key}={value}"
    pat = re.compile(rf"^{re.escape(key)}=.*$", re.M)
    text = pat.sub(lambda _: line, text) if pat.search(text) else text.rstrip("\n") + f"\n{line}\n"
    ENV.write_text(text)
    os.environ[key] = value


def secret_from_env_or_prompt(key: str, help_text: str, url: str) -> str:
    val = env().get(key, "").strip()
    if val:
        ok(f"{key} found in .env")
        return val
    print(f"  {help_text}")
    print(f"  Opening {url}")
    webbrowser.open(url)
    while not val:
        val = getpass(f"  {B}Paste {key} (hidden) and press Enter:{X} ").strip()
    set_env(key, val)
    ok(f"saved {key} to .env (local only, never uploaded)")
    return val


def run(cmd: list[str], check=True, capture=True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=ROOT, check=check, text=True,
                          capture_output=capture)


# ------------------------------------------------------------------ 0. telegram token
def ensure_random_secrets() -> None:
    """Fill in TELEGRAM_WEBHOOK_SECRET and CRON_SECRET with random values if they're empty."""
    import secrets

    for key in ("TELEGRAM_WEBHOOK_SECRET", "CRON_SECRET"):
        if not env().get(key):
            set_env(key, secrets.token_urlsafe(24))
            ok(f"generated {key}")


def rotate_telegram_token() -> None:
    step(0, "Telegram bot token (optional rotation)")
    print("  Your current token was pasted in a chat. To rotate: open @BotFather → /revoke → pick your bot.")
    new = getpass(f"  {B}Paste the NEW token, or just press Enter to keep the current one:{X} ").strip()
    if not new:
        ok("keeping current token")
        return
    r = httpx.get(f"https://api.telegram.org/bot{new}/getMe", timeout=20).json()
    if not r.get("ok"):
        fail(f"Telegram rejected that token ({r.get('description')}); keeping the old one")
        return
    set_env("TELEGRAM_BOT_TOKEN", new)
    ok(f"token updated for @{r['result']['username']}")


def google_email() -> str:
    """Email of the account in token.json, so console links open in that account."""
    try:
        sys.path.insert(0, str(ROOT))
        import classroom_service  # noqa: E402
        about = classroom_service.drive().about().get(fields="user(emailAddress)").execute()
        return about["user"]["emailAddress"]
    except Exception:
        return ""


def console_url(url: str) -> str:
    email = google_email()
    return f"{url}&authuser={email}" if email else url


# ------------------------------------------------------------------ 1. drive api
def ensure_drive_api() -> None:
    step(1, "Google Drive API")
    sys.path.insert(0, str(ROOT))
    import classroom_service  # noqa: E402
    from googleapiclient.errors import HttpError  # noqa: E402

    project_number = json.loads((ROOT / "credentials.json").read_text())["installed"]["client_id"].split("-")[0]
    url = f"https://console.developers.google.com/apis/api/drive.googleapis.com/overview?project={project_number}"
    print("  (Google Cloud links open in your KIIT account. If one opens in another account,")
    print("   use the profile picture in the top-right corner to switch.)")
    for attempt in range(8):
        try:
            who = classroom_service.drive().about().get(fields="user(emailAddress)").execute()
            ok(f"Drive API works for {who['user']['emailAddress']}")
            return
        except HttpError as e:
            if "accessNotConfigured" not in str(e) and "has not been used" not in str(e):
                raise
            if attempt == 0:
                warn("Drive API is disabled in your Google Cloud project — opening the page.")
                webbrowser.open(url)
                print(f"  {url}")
                pause("Click the blue ENABLE button, then press Enter here…")
            else:
                print("  …waiting for Google to propagate (can take a minute)")
                time.sleep(20)
    fail("Drive API still not reachable — re-run ./deploy.sh in a few minutes.")
    sys.exit(1)


# ------------------------------------------------------------------ 2. oauth publish
def ensure_oauth_published() -> None:
    step(2, "Publish the Google OAuth app (so the login never expires)")
    if env().get("OAUTH_PUBLISHED") == "1":
        ok("already published and re-logged in")
        return
    project_id = json.loads((ROOT / "credentials.json").read_text())["installed"]["project_id"]
    if yes("Is your OAuth consent screen set to 'Internal' (KIIT-only)?"):
        set_env("OAUTH_PUBLISHED", "1")
        ok("Internal app, so nothing to publish and the login won't expire")
        return
    url = console_url(f"https://console.cloud.google.com/auth/audience?project={project_id}")
    print("  In the page that opens: click  PUBLISH APP  → Confirm.")
    print("  (Google shows an 'unverified app' notice — that's fine for personal use.)")
    webbrowser.open(url)
    print(f"  {url}")
    if not yes("Did you publish it (status now says 'In production')?"):
        warn("Skipped — your Google login will expire every 7 days until you do this.")
        return
    print("  Re-logging in so you get a non-expiring token. A browser window will open — choose your @kiit.ac.in account.")
    pause()
    import auth_once  # noqa: E402
    auth_once.main()
    for k, v in env().items():
        os.environ[k] = v
    set_env("OAUTH_PUBLISHED", "1")
    ok("fresh long-lived token saved")


# ------------------------------------------------------------------ 3. github
def push_to_github() -> str:
    step(3, "Push code to GitHub (public repo, secrets stay local)")
    if run(["gh", "auth", "status"], check=False).returncode != 0:
        print("  Logging in to GitHub (follow the prompts)…")
        run(["gh", "auth", "login", "-w"], capture=False)
    if not (ROOT / ".git").exists():
        run(["git", "init", "-q"])
    run(["git", "add", "-A"])
    tracked = run(["git", "ls-files"]).stdout.split()
    leaked = [f for f in tracked if f in (".env", "credentials.json", "token.json", "local.db")]
    if leaked:
        fail(f"Refusing to continue: secret files staged {leaked}. Check .gitignore.")
        sys.exit(1)
    if run(["git", "status", "--porcelain"]).stdout.strip():
        run(["git", "commit", "-q", "-m",
             "Olivander deploy"])
    run(["git", "branch", "-M", "main"])
    view = run(["gh", "repo", "view", REPO_NAME, "--json", "url", "-q", ".url"], check=False)
    if view.returncode != 0:
        if "origin" in run(["git", "remote"]).stdout.split():  # e.g. cloned from someone else's repo
            run(["git", "remote", "remove", "origin"])
        run(["gh", "repo", "create", REPO_NAME, "--public", "--source=.", "--remote=origin", "--push"])
        url = run(["gh", "repo", "view", REPO_NAME, "--json", "url", "-q", ".url"]).stdout.strip()
        ok(f"created public repo {url}")
    else:
        url = view.stdout.strip()
        if "origin" not in run(["git", "remote"]).stdout.split():
            run(["git", "remote", "add", "origin", url + ".git"])
        else:
            run(["git", "remote", "set-url", "origin", url + ".git"])
        run(["git", "push", "-q", "-u", "origin", "main"])
        ok(f"pushed to {url}")
    wait_for_image(url)
    return url


def wait_for_image(url: str) -> None:
    """Wait for the GitHub Actions run that builds the Docker image for this commit."""
    sha = run(["git", "rev-parse", "HEAD"]).stdout.strip()
    repo = url.replace("https://github.com/", "")
    print("  Building the app image on GitHub (about 1-2 min)…")
    for _ in range(60):
        out = run(["gh", "run", "list", "-R", repo, "-w", "Build image", "-c", sha,
                   "--json", "status,conclusion", "-q", ".[0].status+\" \"+.[0].conclusion"], check=False).stdout.strip()
        if out.startswith("completed"):
            if out.endswith("success"):
                ok("image built")
                return
            fail(f"image build failed: see {url}/actions")
            sys.exit(1)
        time.sleep(10)
    fail(f"image build timed out: see {url}/actions")
    sys.exit(1)


# ------------------------------------------------------------------ 4. render
def _render(method: str, path: str, key: str, **kw) -> httpx.Response:
    r = httpx.request(method, RENDER + path, headers={"Authorization": f"Bearer {key}",
                                                      "Accept": "application/json"}, timeout=60, **kw)
    return r


def render_env_vars() -> list[dict]:
    e = env()
    out = [{"key": k, "value": v} for k, v in e.items() if k not in LOCAL_ONLY_KEYS | {"OAUTH_PUBLISHED"} and v]
    out.append({"key": "PYTHON_VERSION", "value": "3.12.8"})
    return out


def deploy_render(repo_url: str) -> str:
    step(4, "Deploy to Render (free web service)")
    key = secret_from_env_or_prompt(
        "RENDER_API_KEY", "Create an API key: Account Settings → API Keys → Create API Key.",
        "https://dashboard.render.com/u/settings#api-keys")

    r = _render("GET", "/owners", key, params={"limit": 20})
    if r.status_code == 401:
        fail("Render rejected the API key. Delete RENDER_API_KEY from .env and re-run.")
        sys.exit(1)
    owners = [o["owner"] for o in r.json()]
    owner = owners[0]
    if len(owners) > 1:
        for i, o in enumerate(owners, 1):
            print(f"   {i}. {o['name']} ({o['type']})")
        owner = owners[int(input("  Which workspace number? ") or 1) - 1]
    ok(f"Render workspace: {owner['name']}")

    existing = _render("GET", "/services", key, params={"name": SERVICE_NAME, "ownerId": owner["id"]}).json()
    if existing:
        svc = existing[0]["service"]
        ok(f"service exists ({svc['serviceDetails'].get('url')}) — updating env vars + redeploying")
        r = _render("PUT", f"/services/{svc['id']}/env-vars", key, json=render_env_vars())
        r.raise_for_status()
        r = _render("POST", f"/services/{svc['id']}/deploys", key, json={"imageUrl": image()})
        if r.status_code not in (201, 202):
            fail(f"deploy trigger failed: {r.status_code} {r.text[:300]}")
            sys.exit(1)
        time.sleep(3)
        deploy_id = _render("GET", f"/services/{svc['id']}/deploys", key, params={"limit": 1}).json()[0]["deploy"]["id"]
    else:
        body = {
            "type": "web_service", "name": SERVICE_NAME, "ownerId": owner["id"],
            # Render runs the public Docker image GitHub builds, so it never needs GitHub access.
            "image": {"ownerId": owner["id"], "imagePath": image()},
            "envVars": render_env_vars(),
            "serviceDetails": {
                "runtime": "image", "plan": "free", "region": "ohio",  # same region as the Neon database (us-east-2)
                "healthCheckPath": "/health", "numInstances": 1,
            },
        }
        for attempt in range(3):
            r = _render("POST", "/services", key, json=body)
            if r.status_code == 201:
                break
            msg = r.text[:400]
            if any(w in msg.lower() for w in ("repo", "github", "access", "not found")) and attempt < 2:
                warn(f"Render can't fetch the repo ({r.status_code}: {msg})")
                print(f"  Make sure {repo_url} is public:  gh repo edit {REPO_NAME} --visibility public --accept-visibility-change-consequences")
                pause("Press Enter to retry…")
                continue
            fail(f"Render create failed: {r.status_code} {msg}")
            sys.exit(1)
        data = r.json()
        svc, deploy_id = data["service"], data.get("deployId")
        ok(f"service created: {svc.get('dashboardUrl')}")
        if not deploy_id:
            time.sleep(5)
            deploy_id = _render("GET", f"/services/{svc['id']}/deploys", key, params={"limit": 1}).json()[0]["deploy"]["id"]

    url = svc["serviceDetails"]["url"].rstrip("/")
    print("  Building & deploying (first build takes ~3-6 min)…")
    last, t0 = None, time.time()
    while time.time() - t0 < 1200:
        status = _render("GET", f"/services/{svc['id']}/deploys/{deploy_id}", key).json().get("status")
        if status != last:
            print(f"    status: {status}")
            last = status
        if status == "live":
            break
        if status in ("build_failed", "update_failed", "pre_deploy_failed", "canceled", "deactivated"):
            fail(f"deploy {status}. Logs: {svc.get('dashboardUrl')}/logs")
            sys.exit(1)
        time.sleep(10)
    for _ in range(12):
        try:
            h = httpx.get(f"{url}/health", timeout=60)
            if h.status_code == 200:
                ok(f"live at {url}  ({h.text})")
                set_env("PUBLIC_URL", url)
                return url
        except httpx.HTTPError:
            pass
        time.sleep(10)
    fail(f"{url}/health did not answer. Check logs: {svc.get('dashboardUrl')}/logs")
    sys.exit(1)


# ------------------------------------------------------------------ 5. telegram webhook
def set_webhook(url: str) -> None:
    step(5, "Telegram webhook")
    e = env()
    token = e["TELEGRAM_BOT_TOKEN"]
    api = f"https://api.telegram.org/bot{token}"
    r = httpx.post(f"{api}/setWebhook", json={"url": f"{url}/webhook/telegram",
                                              "secret_token": e["TELEGRAM_WEBHOOK_SECRET"],
                                              "allowed_updates": ["message", "callback_query"], "drop_pending_updates": True},
                   timeout=30).json()
    if not r.get("ok"):
        fail(f"setWebhook failed: {r}")
        sys.exit(1)
    sys.path.insert(0, str(ROOT))
    import help_bot  # noqa: E402

    httpx.post(f"{api}/setMyCommands", json={"commands": [
        {"command": c, "description": d} for c, d in help_bot.COMMANDS]}, timeout=30)
    ok(f"webhook → {url}/webhook/telegram")
    set_bot_profile(api)


BOT_SHORT_DESCRIPTION = "Your Google Classroom on autopilot 🪄"
BOT_DESCRIPTION = ("🪄 I check your Google Classroom twice a day, solve new assignments with Gemini "
                   "and send them here as clean PDFs.\n\nPress Start, then send /help.")


def set_bot_profile(api: str) -> None:
    """Profile photo + descriptions. The photo is only re-uploaded when assets/olivander.jpg changes."""
    import hashlib

    for method, field, value in (("setMyShortDescription", "short_description", BOT_SHORT_DESCRIPTION),
                                 ("setMyDescription", "description", BOT_DESCRIPTION)):
        httpx.post(f"{api}/{method}", json={field: value}, timeout=30)
    photo = ROOT / "assets" / "olivander.jpg"
    if not photo.exists():
        return
    digest = hashlib.sha256(photo.read_bytes()).hexdigest()[:16]
    if env().get("BOT_PHOTO_HASH") == digest:
        ok("bot profile photo already up to date")
        return
    with open(photo, "rb") as fh:
        r = httpx.post(f"{api}/setMyProfilePhoto",
                       data={"photo": json.dumps({"type": "static", "photo": "attach://avatar"})},
                       files={"avatar": ("olivander.jpg", fh, "image/jpeg")}, timeout=60).json()
    if r.get("ok"):
        set_env("BOT_PHOTO_HASH", digest)
        ok("bot profile photo set")
    else:
        warn(f"couldn't set the photo automatically ({r.get('description')}). "
             "In Telegram: @BotFather → /setuserpic → pick your bot → send assets/olivander.jpg")


# ------------------------------------------------------------------ 6. cron-job.org
def setup_cron(url: str) -> None:
    times = ", ".join(f"{h:02d}:{m[0]:02d}" for _, h, m in POLL_SCHEDULE)
    step(6, f"cron-job.org (check Classroom at {times} India time)")
    key = secret_from_env_or_prompt(
        "CRONJOB_API_KEY",
        "Sign up / log in at cron-job.org, then Settings → API → Create API key (leave IP restriction empty).",
        "https://console.cron-job.org/settings")
    h = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    job_url = f"{url}/cron/poll?secret={env()['CRON_SECRET']}"
    r = httpx.get(f"{CRONJOB}/jobs", headers=h, timeout=30)
    if r.status_code == 401:
        fail("cron-job.org rejected the key. Delete CRONJOB_API_KEY from .env and re-run.")
        sys.exit(1)
    wanted = {f"Olivander poll {name}": (job_url, [hour], minutes) for name, hour, minutes in POLL_SCHEDULE}
    if KEEP_AWAKE_HOURS:
        first, last = KEEP_AWAKE_HOURS
        wanted["Olivander keep-awake"] = (f"{url}/ping", list(range(first, last + 1)), [0, 10, 20, 30, 40, 50])
    existing = {}
    for j in r.json().get("jobs", []):
        if j.get("title") in wanted:
            existing[j["title"]] = j
        elif (j.get("title") or "").startswith("Olivander") or "/cron/poll" in (j.get("url") or ""):
            httpx.delete(f"{CRONJOB}/jobs/{j['jobId']}", headers=h, timeout=30).raise_for_status()
            ok(f"removed old job '{j.get('title')}'")
        time.sleep(1)  # cron-job.org allows ~1 request/second
    for title, (target, hours, minutes) in wanted.items():
        job = {"url": target, "enabled": True, "title": title, "saveResponses": False,
               "requestMethod": 0, "requestTimeout": 30,
               "schedule": {"timezone": "Asia/Kolkata", "expiresAt": 0, "hours": hours, "mdays": [-1],
                            "minutes": minutes, "months": [-1], "wdays": [-1]}}
        if title in existing:
            r = httpx.patch(f"{CRONJOB}/jobs/{existing[title]['jobId']}", headers=h, json={"job": job}, timeout=30)
        else:
            r = httpx.put(f"{CRONJOB}/jobs", headers=h, json={"job": job}, timeout=30)
        if r.status_code != 200:
            fail(f"cron-job.org failed for '{title}': {r.status_code} {r.text[:300]}")
            sys.exit(1)
        when = (f"every 10 min, {hours[0]:02d}:00–{hours[-1]:02d}:59" if len(hours) > 1
                else f"{hours[0]:02d}:{minutes[0]:02d}")
        ok(f"{title}: {when} India time")
        time.sleep(1)


# ------------------------------------------------------------------ 7. first poll
def first_poll(url: str) -> None:
    step(7, "First poll + hello")
    r = httpx.get(f"{url}/cron/poll", params={"secret": env()["CRON_SECRET"]}, timeout=60)
    ok(f"/cron/poll → {r.status_code}") if r.status_code == 202 else warn(f"/cron/poll → {r.status_code} {r.text[:200]}")
    e = env()
    httpx.post(f"https://api.telegram.org/bot{e['TELEGRAM_BOT_TOKEN']}/sendMessage",
               json={"chat_id": e["TELEGRAM_CHAT_ID"],
                     "text": "🪄 Olivander is live on Render! New Classroom work will be solved and sent here. Send /start for help."},
               timeout=30)
    ok("sent a hello message to your Telegram")


def main() -> None:
    os.chdir(ROOT)
    print(f"{B}Olivander deploy wizard{X} — paste things when asked, otherwise just press Enter.")
    ensure_random_secrets()
    rotate_telegram_token()
    ensure_drive_api()
    ensure_oauth_published()
    repo = push_to_github()
    url = deploy_render(repo)
    set_webhook(url)
    setup_cron(url)
    first_poll(url)
    print(f"\n{G}{B}All done!{X} App: {url}   Repo: {repo}")
    print("Re-run ./deploy.sh any time after changing code or .env — it updates everything in place.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.")
