# Olivander — deployment guide

## ⚡ The lazy way (recommended)
```bash
cd ~/Desktop/olivander && ./deploy.sh
```
The wizard opens each web page it needs, asks you to paste two keys (Render API key, cron-job.org API key),
and does everything below for you: checks the Drive API, publishes your OAuth app, pushes to GitHub, deploys to Render,
registers the Telegram webhook, creates the cron job and sends you a hello on Telegram.
Re-run it any time to redeploy. The manual steps below are only for reference.

Stack: **Render Free Web Service** (FastAPI) + **Neon Postgres** + **cron-job.org** + **Telegram Bot** + **Notion** + **Gemini**.

```
cron-job.org ──every 10 min──▶ GET /cron/poll?secret=…  ──▶ Classroom → Gemini solve ⇄ Gemini review → PDF → Notion → Telegram
Telegram ──────────────────▶ POST /webhook/telegram       ──▶ commands / search agent / solve forwarded files
```

## 0. One-time Google login (local)
```bash
cd ~/Desktop/olivander
.venv/bin/python auth_once.py
```
Log in with your **@kiit.ac.in** account. The script prints `GOOGLE_TOKEN_JSON` and also writes it to `.env`.

> **Important:** in Google Cloud → *Google Auth Platform → Audience*, click **Publish app** ("In production").
> While the app is in *Testing*, refresh tokens expire after **7 days**, and polling stops until you re-run `auth_once.py`.
> If you publish *after* logging in, re-run `auth_once.py` once so you get a long-lived token.

## 1. Neon (already set up)
`DATABASE_URL` is already in `.env`. Tables are created automatically on startup.

## 2. Notion (already set up)
Your `ASSIGNMENTS` page contained a simple table, not a database. The app therefore created an inline database
called **"Olivander Assignments"** inside that page, with the properties Name, Course, Due Date, Status,
Drive Link, Classroom Item ID and Review. Keep the integration connected to that page.

## 3. Push to GitHub (private repo)
```bash
cd ~/Desktop/olivander
git init && git add . && git commit -m "Olivander"
gh repo create olivander --private --source=. --push
```
`.gitignore` already excludes `.env`, `credentials.json` and `token.json`.

## 4. Render
1. https://dashboard.render.com → **New → Blueprint** → choose the repo (it reads `render.yaml`).
   Or use **New → Web Service** with:
   - Runtime **Python 3**, Build `pip install -r requirements.txt`
   - Start `uvicorn main:app --host 0.0.0.0 --port $PORT`, Instance **Free**
2. **Environment**: copy every value from your local `.env`, including the full `GOOGLE_TOKEN_JSON`
   (paste the JSON without the surrounding quotes).
3. Deploy, then open `https://<your-app>.onrender.com/health`. It should return `{"ok":true,...}`.

## 5. Register the Telegram webhook
Open this once in a browser:
```
https://<your-app>.onrender.com/admin/set-webhook?secret=<CRON_SECRET>&url=https://<your-app>.onrender.com
```
This sets the webhook with your secret token and registers the bot's `/` commands.
Then send `/start` to **@Olivander_kiitbot**.

## 6. cron-job.org
1. https://cron-job.org → sign up → **Create cronjob**.
2. URL: `https://<your-app>.onrender.com/cron/poll?secret=<CRON_SECRET>`
3. Schedule: **every 10 minutes**. Request method: GET. Timeout: 30 s.
   The endpoint returns `202` immediately, and the work runs in the background.
4. These pings also keep the free Render instance awake. A cold start takes about 50 s, and the first ping after
   a sleep may time out on cron-job.org's side; that's harmless.

## First poll behaviour
On the very first poll, existing Classroom posts are **indexed but not solved or sent**, so you aren't flooded.
To solve recent ones too, set `BACKFILL_DAYS=7` (for example) before the first poll.

## Telegram usage
| You send | What happens |
|---|---|
| Swipe-reply to a PDF: "gimme the details" | Full assignment text, links and Notion URL |
| Swipe-reply: "mark this done" | Notion Status → Submitted |
| "what's due this week?" | Searches Postgres, then Notion, then live Classroom |
| A PDF / photo / DOCX | Solved and sent back as a PDF, and added to Notion |
| `/pending` `/details <q>` `/done <q>` `/poll` | Shortcuts |

## Gemini models
`GEMINI_MODEL=gemini-3.8-flash`, falling back to `gemini-3.6-flash`, `gemini-3.5-flash-lite`, then `gemini-3.1-flash-lite`
when a model is overloaded (503) or out of quota (429). Gemini 2.5 Pro/Flash are closed to new API keys, and
Gemini 4 needs a paid tier. If you enable billing in AI Studio, set `GEMINI_MODEL=gemini-4-neon` (or another
Gemini 4 model) for stronger solutions. `MAX_REVIEW_ROUNDS` caps the solve → review → revise loop.

## Security
Your Telegram bot token was pasted into a chat. To rotate it: @BotFather → `/revoke`, then update
`TELEGRAM_BOT_TOKEN` in Render and call `/admin/set-webhook` again.
