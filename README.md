<div align="center">

<img src="assets/olivander.png" alt="Olivander logo" width="140" />

# Olivander

**Your Google Classroom, on autopilot, in Telegram.**

Olivander watches your Google Classroom, solves new assignments with Gemini, has a second Gemini pass grade the answer like a strict examiner, then sends you a clean PDF on Telegram and files it on your Notion board.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini-solve%20%2B%20review-8E75B2?logo=googlegemini&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram-bot-26A5E4?logo=telegram&logoColor=white)
![Notion](https://img.shields.io/badge/Notion-tracker-000000?logo=notion&logoColor=white)
![Render](https://img.shields.io/badge/Render-free%20tier-46E3B7?logo=render&logoColor=white)
![Cost](https://img.shields.io/badge/hosting%20cost-%240-brightgreen)
![Mac](https://img.shields.io/badge/setup-macOS-000000?logo=apple&logoColor=white)
![Windows](https://img.shields.io/badge/setup-Windows-0078D6?logo=windows&logoColor=white)

[Features](#-what-it-does) · [Commands](#-bot-commands) · [How it works](#%EF%B8%8F-how-it-works) · [Is it safe 24/7?](#-is-it-safe-to-leave-running-247) · [**Install it yourself**](#-install-it-yourself-step-by-step)

</div>

---

## ✨ What it does

| | |
|---|---|
| ⏰ **Checks Classroom twice a day** | At 6:00 AM and 6:30 PM, outside class hours, it picks up new assignments, announcements and materials from all your active courses. Want it now? Send `/poll`. |
| 📎 **Reads the attachments** | PDFs, Google Docs and Slides, Word files and images from Drive are downloaded and read. Linked Google Forms are detected too. |
| ✍️ **Solves, then double-checks** | Gemini writes the solution. A separate *strict examiner* Gemini call reviews it, and the answer is revised until it passes. |
| 📄 **Sends a polished PDF** | Each solution arrives on Telegram as a formatted PDF. |
| 🗂️ **Keeps Notion in sync** | Every assignment gets a Notion page with its course, due date, status, Drive link and the full solution. |
| 💬 **Chat with it** | Ask *"what's due this week?"* or swipe-reply *"mark this done"*. It searches your assignments, Notion and Classroom to answer. |
| 📤 **One-tap turn-in** | `/turnin` uploads your file to Drive and replies with a button that opens the exact Classroom assignment. |
| 🆘 **Help that understands you** | `/help <question>` gets a short, step-by-step answer from Gemini, based on the bot's own manual. |

## 🤖 Bot commands

| Command | What it does |
|---|---|
| `/help` | The full menu. `/help <question>` asks Gemini how to do something. |
| `/pending` | Assignments you haven't submitted yet. |
| `/details <name>` | Full text, due date, attachment links and Notion page. |
| `/turnin <name>` | Use it as a **file caption**, or reply it to a file: uploads to Drive and gives a one-tap Classroom link. |
| `/done <name>` | Marks an assignment *Submitted* on Notion. |
| `/poll` | Checks Classroom right now. |

**No command needed:**
- 📸 **Send a PDF or a photo of questions:** it gets solved.
- ↩️ **Swipe-reply to any solution PDF:** *"details"*, *"mark this done"*, `/turnin`.
- ❓ **Ask in plain English:** *"what's due tomorrow?"*, *"how do I turn in?"*

### How `/turnin` works

```
You ──▶ 📎 lab5.pdf  caption: /turnin dsa lab 5
Bot ──▶ 📤 Uploaded lab5.pdf to Drive → "Olivander turn-ins"
        DSA Lab 5 · Data Structures · due 5 Dec
        [ Open assignment in Classroom ]  [ ✅ I turned it in ]
```

In Classroom, tap **Add or create → Google Drive**, pick the file, then tap **Turn in**. Back in Telegram, tap **✅ I turned it in** and Notion updates.

> Why not submit automatically? Google's Classroom API only lets an app turn in work for assignments that the same app created. Teacher-posted assignments always need that final tap from you.

## 🏗️ How it works

```mermaid
flowchart LR
    cron([⏰ cron-job.org<br/>6:00 AM & 6:30 PM]) -->|GET /cron/poll| app

    subgraph app [🪄 Olivander · FastAPI on Render]
        poll[Check Classroom] --> read[Read attachments]
        read --> solve[Gemini solves]
        solve --> review{Gemini reviews}
        review -->|needs work| solve
        review -->|approved| pdf[Build PDF]
    end

    gc[(📚 Google Classroom<br/>+ Drive)] <--> poll
    pdf --> notion[(🗂️ Notion)]
    pdf --> tg[💬 Telegram]
    tg -->|commands, files, questions| app
    app <--> db[(🐘 Neon Postgres)]
```

| Layer | Tech |
|---|---|
| Web app | FastAPI + Uvicorn, packaged as a Docker image |
| Hosting | Render free web service (image built by GitHub Actions → GitHub Container Registry) |
| Scheduler | cron-job.org calls `/cron/poll` at 6:00 AM and 6:30 PM India time |
| Database | Neon serverless Postgres, with full-text search over assignments |
| AI | Google Gemini, with an automatic model fallback chain and a solve → review → revise loop |
| Integrations | Google Classroom & Drive APIs, Notion API, Telegram Bot API |
| PDFs | ReportLab (bundled DejaVu fonts), PyMuPDF for reading attachments |

## 🛡️ Is it safe to leave running 24/7?

**Yes, and it costs nothing.** Every service runs on a free plan with no card attached, so the worst that can happen is a service pausing until next month. You'll never get a bill.

| Service | Free allowance | What Olivander uses |
|---|---|---|
| **Render** (the server) | 750 hours/month | About 530 hours. It's kept awake 7 AM to midnight so replies are instant, and sleeps overnight. |
| **Neon** (the database) | 100 compute-hours/month | A couple of hours a month. The database sleeps between checks. |
| **Gemini** | Free-tier rate limits | Only used when a new assignment arrives or you chat. No assignments (e.g. exam season) means zero use. |
| **Google, Telegram, cron-job.org** | Free | Far below any limit. |

**Why only twice a day?** Checking every 10 minutes keeps the database awake about half the time. That's roughly 100 compute-hours a month, right at Neon's free limit, and if it goes over, the bot stops until the next month. Two checks a day, outside class hours, avoids that completely.

> ⚡ From 7 AM to midnight the server is kept awake with a ping that never touches the database, so replies are instant. Overnight it sleeps, so the **first** message after midnight takes about 30 seconds. Change the hours with `KEEP_AWAKE_HOURS` in `setup_deploy.py`.
>
> 🧠 Chat uses the fastest Gemini models. Solving assignments tries **Gemini 4 Hydrogen** first, for the best answers. Models that are rate-limited or overloaded are skipped automatically until they recover, so a busy model never slows a reply.

<details>
<summary><b>Change the check times</b></summary>

Edit `POLL_SCHEDULE` near the top of `setup_deploy.py`, then run the deploy again. The times are in India time, and each time gets two pings 5 minutes apart: the first wakes the server, the second does the check.

```python
POLL_SCHEDULE = [("morning", 6, [0, 5]), ("evening", 18, [30, 35])]   # 6:00 AM and 6:30 PM
```

For checks every 10 minutes during a busy term, use this (it may hit Neon's free limit late in the month):

```python
POLL_SCHEDULE = [(f"{h:02d}h", h, [0, 10, 20, 30, 40, 50]) for h in range(24)]
```

</details>

---

## 🚀 Install it yourself (step by step)

No programming experience needed. Follow the steps in order. Where Mac and Windows differ, there's a 🍎 and a 🪟 version, so do only the one for your computer.

> ⏱️ It takes about **45 minutes** the first time, and most of that is creating free accounts.
> 🪟 Windows support is new. If something doesn't work, please [open an issue](../../issues).

### What you'll end up with
A Telegram bot that only answers you, running on a free server, checking your Google Classroom twice a day.

### Step 1 · Install the tools

You need three free programs: **Python** (runs the app), **Git** (downloads and uploads code) and **GitHub CLI** (lets the setup wizard talk to GitHub).

<details open>
<summary><b>🍎 Mac</b></summary>

1. Open **Terminal**: press `⌘ Space`, type `Terminal`, press Enter.
2. Install **Homebrew**, an app installer for Mac. Paste this, press Enter, and type your Mac password when asked (it stays invisible while you type, which is normal):
   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```
   When it finishes, it may print **"Next steps"** with two or three commands. Copy and run those too.
3. Install the three tools:
   ```bash
   brew install python@3.12 git gh
   ```
4. Check that it worked. This should print a version like `Python 3.12.x`:
   ```bash
   python3.12 --version
   ```

</details>

<details open>
<summary><b>🪟 Windows</b></summary>

1. Open **PowerShell**: press the `Windows` key, type `PowerShell`, press Enter.
2. Install the three tools, one line at a time. Click **Yes** if Windows asks for permission:
   ```powershell
   winget install -e --id Python.Python.3.12
   winget install -e --id Git.Git
   winget install -e --id GitHub.cli
   ```
   > No `winget`? Download and install these by hand instead: [Python 3.12](https://www.python.org/downloads/) (**tick "Add python.exe to PATH"** on the first screen!), [Git](https://git-scm.com/download/win) and [GitHub CLI](https://cli.github.com/).
3. **Close PowerShell and open it again**, so it notices the new programs.
4. Check that it worked. This should print `Python 3.12.x`:
   ```powershell
   py -3.12 --version
   ```

</details>

### Step 2 · Tell Git your name and log in to GitHub

Don't have a GitHub account? Make one free at [github.com/signup](https://github.com/signup). Then run these, using your own name and email:

```bash
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
gh auth login
```

For `gh auth login`, choose **GitHub.com**, then **HTTPS**, answer **Yes**, then **Login with a web browser**. Copy the code it shows, press Enter, and paste the code into the page that opens.

### Step 3 · Download Olivander

In the same Terminal or PowerShell window:

```bash
git clone https://github.com/prateek-090/olivander-app.git
cd olivander-app
```

You now have an `olivander-app` folder in your home folder. **Every command from here on runs inside this folder.** If you close the window, run `cd olivander-app` again first.

### Step 4 · Set up Python for the project

<table>
<tr><th>🍎 Mac</th><th>🪟 Windows</th></tr>
<tr><td>

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

</td><td>

```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

</td></tr>
</table>

This takes a minute or two. Lots of text scrolling past is normal.

### Step 5 · Create your settings file

<table>
<tr><th>🍎 Mac</th><th>🪟 Windows</th></tr>
<tr><td>

```bash
cp .env.example .env
open -e .env
```

</td><td>

```powershell
copy .env.example .env
notepad .env
```

</td></tr>
</table>

A text file called `.env` opens. **Keep it open.** In Step 6 you'll paste a value after the `=` on each line. Never share this file: it holds your passwords.

### Step 6 · Get your keys (one free account at a time)

<details>
<summary><b>6a · 🤖 Telegram bot: <code>TELEGRAM_BOT_TOKEN</code> and <code>TELEGRAM_CHAT_ID</code></b></summary>

1. In Telegram, search for **@BotFather** (it has a blue tick) and open it.
2. Send `/newbot`. Pick a display name (e.g. `My Olivander`), then a username that ends in `bot` (e.g. `myolivander_bot`).
3. BotFather replies with a token like `123456789:AAH...`. Paste it after `TELEGRAM_BOT_TOKEN=`.
4. Search for **@userinfobot**, open it and press **Start**. It replies with your **Id**, a number. Paste it after `TELEGRAM_CHAT_ID=`.
5. Open **your new bot** and press **Start** once, so it's allowed to message you.

</details>

<details>
<summary><b>6b · ✨ Gemini AI: <code>GEMINI_API_KEY</code></b></summary>

1. Go to [aistudio.google.com/apikey](https://aistudio.google.com/apikey) and sign in with any Google account.
2. Click **Create API key**, then copy it.
3. Paste it after `GEMINI_API_KEY=`. Leave the `GEMINI_MODEL` lines as they are.

</details>

<details>
<summary><b>6c · 🗂️ Notion: <code>NOTION_TOKEN</code> and <code>NOTION_DATABASE_ID</code></b></summary>

1. Go to [notion.so/profile/integrations](https://www.notion.so/profile/integrations), then click **New integration**.
2. Name it `Olivander`, pick your workspace, set the type to **Internal**, and click **Save**.
3. Copy the **Internal Integration Secret** (it starts with `ntn_`) and paste it after `NOTION_TOKEN=`.
4. In Notion, create a new empty page called **Assignments**.
5. On that page, click **•••** (top-right), then **Connections**, then **Olivander**, then **Confirm**.
6. Click **Share**, then **Copy link**. The link ends in a 32-character code, like `…Assignments-1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d`. Paste **just that code** after `NOTION_DATABASE_ID=`.

Olivander creates its assignment table inside that page by itself.

</details>

<details>
<summary><b>6d · 🐘 Neon database: <code>DATABASE_URL</code></b></summary>

1. Sign up at [neon.tech](https://neon.tech) (signing in with Google is fine).
2. Create a project. Any name works. For region, choose **AWS US East 2 (Ohio)**, which is the same place the server runs, so it's fast.
3. On the dashboard, click **Connect**, make sure **Connection pooling** is on, and copy the connection string. It starts with `postgresql://`.
4. Paste it after `DATABASE_URL=`.

</details>

<details>
<summary><b>6e · 📚 Google Classroom access: <code>credentials.json</code></b></summary>

This is the longest step. Take it slowly.

1. Go to [console.cloud.google.com](https://console.cloud.google.com).
   > ⚠️ **Use your school Google account**, the one your Classroom is on. If you're signed into several Google accounts, check the profile picture in the top-right corner. If it's wrong, click it and switch.
2. At the top, click the project picker, then **New project**. Name it `Olivander` and click **Create**. Make sure it's selected in the picker afterwards.
3. Turn on two APIs. Open each link, check that your project is selected, and click **Enable**:
   - [Google Classroom API](https://console.cloud.google.com/apis/library/classroom.googleapis.com)
   - [Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com)
4. Go to [Google Auth Platform](https://console.cloud.google.com/auth/overview) and click **Get started**:
   - App name: `Olivander`. Support email: your email.
   - **Audience:** choose **Internal** if you see it (school accounts usually do). That's the best option. Otherwise choose **External**.
   - Contact email: your email. Agree, then click **Create**.
   - **External only:** open **Audience**, then under **Test users** click **Add users** and add your own email.
5. Open **Clients**, then **Create client**. Set **Application type** to **Desktop app**, name it anything, and click **Create**.
6. Click **Download JSON**. Rename the downloaded file to exactly **`credentials.json`** and move it into your `olivander-app` folder.

</details>

<details>
<summary><b>6f · ☁️ Render and ⏰ cron-job.org: just sign up</b></summary>

- Sign up at [render.com](https://render.com) (free, no card needed).
- Sign up at [cron-job.org](https://cron-job.org) (free).

You don't paste anything yet. The setup wizard opens the right pages and asks for these keys in Step 8.

</details>

**Save the `.env` file now** (`⌘ S` on Mac, `Ctrl S` on Windows). The remaining lines (`TELEGRAM_WEBHOOK_SECRET`, `CRON_SECRET`, `GOOGLE_TOKEN_JSON`) fill themselves in automatically.

<details>
<summary>What does each line in <code>.env</code> mean?</summary>

| Line | What it is | Where it comes from |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Your bot's password | BotFather (6a) |
| `TELEGRAM_CHAT_ID` | Your Telegram ID. The bot ignores everyone else. | @userinfobot (6a) |
| `TELEGRAM_WEBHOOK_SECRET`, `CRON_SECRET` | Random passwords that protect the server | Created by the wizard |
| `NOTION_TOKEN`, `NOTION_DATABASE_ID` | Access to your Notion page | 6c |
| `GEMINI_API_KEY` | Access to Gemini AI | 6b |
| `GEMINI_MODEL`, `GEMINI_FALLBACK_MODEL` | Which Gemini models to try, in order | Leave as is |
| `MAX_REVIEW_ROUNDS` | How many times the examiner can send an answer back | Leave as is |
| `DATABASE_URL` | Your Neon database | 6d |
| `BACKFILL_DAYS` | On the first run, how many days of old assignments to solve (`0` = none, just remember them) | Leave as `0` |
| `GOOGLE_TOKEN_JSON` | Your Google login | Created in Step 7 |

</details>

### Step 7 · Log in to Google (once)

<table>
<tr><th>🍎 Mac</th><th>🪟 Windows</th></tr>
<tr><td>

```bash
.venv/bin/python auth_once.py
```

</td><td>

```powershell
.venv\Scripts\python auth_once.py
```

</td></tr>
</table>

A browser window opens:
1. Choose your **school Google account**.
2. If you see *"Google hasn't verified this app"*, click **Continue**. It's your own app.
3. Tick all the boxes and click **Continue**.

You should see **✅ Saved token.json** in the terminal.

### Step 8 · Deploy 🚀

<table>
<tr><th>🍎 Mac</th><th>🪟 Windows</th></tr>
<tr><td>

```bash
./deploy.sh
```

</td><td>

```powershell
.\deploy.bat
```
or double-click **`deploy.bat`** in the folder

</td></tr>
</table>

The wizard walks you through everything. Here's what to do at each step:

| Wizard step | What you do |
|---|---|
| **0 · Telegram token** | Press **Enter**. |
| **1 · Google Drive API** | Nothing; it should say ✔. |
| **2 · OAuth app** | If you chose **Internal** in 6e, answer `y`. If you chose **External**, answer `n`. The page that opens has a **Publish app** button: click it, then answer `y` to "Did you publish it?" Publishing stops your login from expiring every 7 days. |
| **3 · GitHub** | Nothing. It uploads the code (never your `.env` or keys) and builds the app. Takes about 2 minutes. |
| **4 · Render** | A page opens: click **Create API Key**, copy it, paste it into the terminal (it stays invisible, which is normal) and press Enter. Then wait 3–6 minutes. |
| **5 · Telegram webhook** | Nothing. |
| **6 · cron-job.org** | A page opens: go to **Settings → API → Create API key** (leave IP restriction empty), copy the key and paste it. |
| **7 · First check** | Nothing. You'll get a 🪄 hello message on Telegram. |

When it prints **All done!**, you're live. 🎉

### Step 9 · Try it

In Telegram, send your bot:
- `/help`: the menu
- `/poll`: checks Classroom right now
- `/help how do I turn in an assignment?`: Gemini explains it

**Updating later:** after you change anything (code, keys in `.env`, check times), just run Step 8 again. It only updates what changed.

### 🧯 Troubleshooting

| Problem | Fix |
|---|---|
| Google pages open in the **wrong Google account** | Your browser opens your first-signed-in account. Click the profile picture (top-right) and switch, or use a separate browser profile for your school account. |
| *"Drive API has not been used in project…"* | Enable the Drive API (6e, step 3), wait 2–3 minutes and run the wizard again. |
| *"Access blocked: …has not completed verification"* during Google login | You chose **External** but didn't add yourself as a test user (6e, step 4). |
| `python3.12` / `py` **not found** | Close and reopen the terminal. On Windows, reinstall Python with **"Add python.exe to PATH"** ticked. |
| `./deploy.sh: Permission denied` (Mac) | Run `chmod +x deploy.sh` once, then try again. |
| Render says it **can't see the GitHub repo** | You don't need that connection: the wizard deploys the ready-built Docker image instead, so just run it again. |
| Bot takes **about a minute** to reply | The free server was asleep. The next replies are fast. |
| Logs show **Gemini 429 / 503** | Gemini is busy or rate-limited. Olivander automatically falls back to other models. |
| Your Google login stopped working after about 7 days | Your OAuth app is still in *Testing*. Publish it (wizard step 2), then redo Step 7 and Step 8. |

<details>
<summary><b>Run it on your own computer instead (for developers)</b></summary>

```bash
.venv/bin/uvicorn main:app --reload          # Windows: .venv\Scripts\uvicorn main:app --reload
curl "http://localhost:8000/cron/poll?secret=$CRON_SECRET"
```

Leave `DATABASE_URL` empty to use a local SQLite file instead of Neon.

</details>

## 📁 Project layout

```
main.py               FastAPI app: /health, /cron/poll, Telegram webhook, commands, /turnin
pipeline.py           One check: fetch → solve → Notion → Telegram, with retry/queueing
classroom_service.py  Classroom + Drive: fetch posts, download/extract attachments, uploads
solver.py             Gemini solve ⇄ strict-examiner review loop
llm.py                Gemini client, model fallback, defensive response parsing
search_agent.py       Chat assistant (Gemini function-calling over DB, Notion, Classroom)
help_bot.py           Command menu, /help text, Gemini help desk
textfmt.py            Short course names and friendly dates for messages
notion_service.py     Notion database schema, pages and statuses
pdf_builder.py        Markdown → PDF
telegram_client.py    Telegram Bot API wrapper (messages, files, buttons)
database.py           Postgres (or local SQLite) storage
auth_once.py          One-time Google login → token
setup_deploy.py       Deploy wizard (run via deploy.sh on Mac, deploy.bat on Windows)
assets/               Logo / bot profile photo (regenerate with assets/make_avatar.py)
```

## 🔒 Security

- **Secrets stay out of the repo.** `.env`, `credentials.json` and `token.json` are git-ignored and live only on your computer and in Render's environment variables.
- **Only you can use the bot.** It ignores every Telegram chat except yours.
- **Protected endpoints.** The webhook checks Telegram's secret token header, and `/cron/poll` requires `CRON_SECRET`.
- **Minimal Google access.** Read-only access to Classroom and Drive. The only write access is `drive.file`, which lets the app touch only the files it uploads itself.

## ⚠️ Fair use

Olivander is a study aid. Read the solutions, learn from them, and follow your institution's academic-integrity rules. You're responsible for what you submit.

<div align="center">

Made with ☕ by [Prateek](https://github.com/prateek-090) for KIIT students · Powered by Gemini

</div>
