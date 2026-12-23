# HMT Watches Telegram Alert Bot

Checks [hmtwatches.in](https://www.hmtwatches.in/all_product) about every minute (a 5-minute cron job that loops 1-minute checks) via **GitHub Actions** and sends a **Telegram** alert when a watch matching your keywords is in stock. Restocks alert again after an item goes out of stock.

## Local run
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
python -m app.check_once
```

## Deploy (GitHub Actions)
1. Push this repo to GitHub (private is fine).
2. Settings → Secrets and variables → Actions:
   - Secrets: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
   - Variable: `WATCH_KEYWORDS` (e.g. `kohinoor,janata,tareeq,stellar,pilot,sangam`; `all` for everything)
3. Settings → Actions → General → Workflow permissions → **Read and write**.
4. Actions tab → "HMT stock check" → Run workflow to test.

`state.json` (already-notified URLs) is committed back to the repo by the workflow.

## Telegram commands
Each run reads new messages first, so replies arrive within ~5-10 minutes:
`help`, `status`, `check`, `watch <keyword>`, `watch all`, `unwatch <keyword>`.
Keywords you change via chat are stored in `state.json` and override `WATCH_KEYWORDS`.

## Telegram users
- `TELEGRAM_CHAT_ID` = owner (master): can use every command, including `watch` / `unwatch`.
- Viewers (alerts, `status`, `check`, `find`, `help`) are managed from chat by the owner and saved in `state.json`.
- Owner commands: `approve <chat id>`, `remove <chat id>`, `users`.
- Strangers are told their request went to the owner. The owner gets a private message with their name, username and chat ID (and phone number only if they tap the "Share my phone number" button), then replies `approve <chat id>` to add them.
