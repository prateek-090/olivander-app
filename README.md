<div align="center">

# 🪄 Olivander

**Your Google Classroom, on autopilot, in Telegram.**

Olivander watches your Google Classroom, solves new assignments with Gemini, has a second Gemini pass grade the answer like a strict examiner, then sends you a clean PDF on Telegram and files it on your Notion board.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini-solve%20%2B%20review-8E75B2?logo=googlegemini&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram-bot-26A5E4?logo=telegram&logoColor=white)
![Notion](https://img.shields.io/badge/Notion-tracker-000000?logo=notion&logoColor=white)
![Render](https://img.shields.io/badge/Render-free%20tier-46E3B7?logo=render&logoColor=white)
![Cost](https://img.shields.io/badge/hosting%20cost-%240-brightgreen)

</div>

---

## ✨ What it does

| | |
|---|---|
| 🔄 **Polls Classroom every 10 min** | Picks up new assignments, announcements and materials across all your active courses. |
| 📎 **Reads the attachments** | PDFs, Google Docs/Slides, Word files and images from Drive are downloaded and read. Linked Google Forms are detected too. |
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
    cron([⏰ cron-job.org<br/>every 10 min]) -->|GET /cron/poll| app

    subgraph app [🪄 Olivander · FastAPI on Render]
        poll[Poll Classroom] --> read[Read attachments]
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
| Hosting | Render free web service (image built by GitHub Actions → GHCR) |
| Scheduler | cron-job.org hits `/cron/poll` every 10 minutes |
| Database | Neon serverless Postgres, with full-text search over assignments |
| AI | Google Gemini, with an automatic model fallback chain and a solve → review → revise loop |
| Integrations | Google Classroom & Drive APIs, Notion API, Telegram Bot API |
| PDFs | ReportLab (bundled DejaVu fonts), PyMuPDF for reading attachments |

## 📁 Project layout

```
main.py               FastAPI app: /health, /cron/poll, Telegram webhook, commands, /turnin
pipeline.py           One polling pass: fetch → solve → Notion → Telegram, with retry/queueing
classroom_service.py  Classroom + Drive: fetch posts, download/extract attachments, uploads
solver.py             Gemini solve ⇄ strict-examiner review loop
llm.py                Gemini client, model fallback, defensive response parsing
search_agent.py       Chat assistant (Gemini function-calling over DB, Notion, Classroom)
help_bot.py           Command menu, /help text, Gemini help desk
notion_service.py     Notion database schema, pages and statuses
pdf_builder.py        Markdown → PDF
telegram_client.py    Telegram Bot API wrapper (messages, files, buttons)
database.py           Postgres (or local SQLite) storage
auth_once.py          One-time Google login → token
setup_deploy.py       Interactive deploy wizard (run via ./deploy.sh)
```

## 🚀 Run your own

<details>
<summary><b>1. What you need</b></summary>

- A **Google Cloud project** with the *Classroom* and *Drive* APIs enabled, and a **Desktop OAuth client**. Save it as `credentials.json`.
- A **Telegram bot** from [@BotFather](https://t.me/BotFather), and your chat ID.
- A **Notion integration** token, with the integration connected to the page that will hold your assignments.
- A **Gemini API key** from [Google AI Studio](https://aistudio.google.com/).
- A free **Neon** Postgres database.
- Free **Render** and **cron-job.org** accounts, plus the GitHub CLI (`gh`).

</details>

<details>
<summary><b>2. Configure</b></summary>

```bash
git clone https://github.com/prateek-090/olivander-app.git && cd olivander-app
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # fill in your keys
.venv/bin/python auth_once.py   # Google login, writes token.json + GOOGLE_TOKEN_JSON
```

| Variable | Purpose |
|---|---|
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Your bot, and the only chat it will answer |
| `TELEGRAM_WEBHOOK_SECRET`, `CRON_SECRET` | Random strings that protect the webhook and the poll endpoint |
| `NOTION_TOKEN`, `NOTION_DATABASE_ID` | Notion integration and target page |
| `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_FALLBACK_MODEL` | Gemini key, main model, comma-separated fallbacks |
| `MAX_REVIEW_ROUNDS` | How many review → revise rounds to allow |
| `DATABASE_URL` | Neon Postgres URL (leave empty to use local SQLite) |
| `BACKFILL_DAYS` | On the first run, how many days of old posts to solve (0 = index only) |
| `GOOGLE_TOKEN_JSON` | Written by `auth_once.py` |

</details>

<details>
<summary><b>3. Deploy with one command</b></summary>

```bash
./deploy.sh
```

The wizard checks your Google setup, then:
1. Pushes the code to GitHub. GitHub Actions builds the Docker image.
2. Deploys that image to Render.
3. Registers the Telegram webhook and the command menu.
4. Creates the 10-minute cron job.
5. Sends you a hello message.

Re-run it any time to ship changes.

</details>

<details>
<summary><b>Run locally</b></summary>

```bash
.venv/bin/uvicorn main:app --reload
curl "http://localhost:8000/cron/poll?secret=$CRON_SECRET"
```

</details>

## 🔒 Security

- **Secrets stay out of the repo.** `.env`, `credentials.json` and `token.json` are git-ignored and live only on your machine and in Render's environment variables.
- **Only you can use the bot.** It ignores every Telegram chat except yours.
- **Protected endpoints.** The webhook checks Telegram's secret token header, and `/cron/poll` requires `CRON_SECRET`.
- **Minimal Google access.** Read-only access to Classroom and Drive. The only write access is `drive.file`, which lets the app touch only the files it uploads itself.

## ⚠️ Fair use

Olivander is a study aid. Read the solutions, learn from them, and follow your institution's academic-integrity rules. You're responsible for what you submit.

<div align="center">

Made with ☕ for KIIT students · Powered by Gemini

</div>
