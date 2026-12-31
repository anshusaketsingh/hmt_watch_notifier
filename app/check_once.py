"""One run: read Telegram commands, check HMT stock, send alerts and replies."""
import asyncio
import json
import logging
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

from app.config import settings
from app.notifier import format_listing, format_stock_alert, get_updates, send_telegram_message
from app.scraper import BlockedError, fetch_all_watches, fetch_store_watches, filter_watches, parse_price_limit
from app.state import BotState

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # URLs contain the bot token
logger = logging.getLogger("check_once")

HELP = (
    "HMT Watch Bot - checks hmtwatches.in every 60s (30s during restocks).\n"
    "Replies arrive within ~10s while a job is active.\n\n"
    "Commands:\n"
    "- status : your keywords + all matching watches (in stock & out of stock) with links\n"
    "- watchlist : list all watches currently being tracked (in stock & out of stock)\n"
    "- check : only the matching watches in stock right now\n"
    "- find <name> : one-time search, e.g. 'find kohinoor' (doesn't change your list)\n"
    "- help : show this message\n\n"
    "You get an automatic alert whenever a matching watch comes into stock."
)
OWNER_HELP = (
    "\n\nOwner-only commands:\n"
    "- approve <chat id> : give someone view access\n"
    "- remove <chat id> : revoke access\n"
    "- users : list who has access\n"
    "- watch <keyword> : add a keyword to get alerts for (e.g. watch pilot)\n"
    "- watch all : get alerts for every watch\n"
    "- unwatch <keyword> : remove a keyword\n"
    "- price <amount> : set upper INR price limit (e.g. price 5k, or 'price off')"
)


def parse_commands(state: BotState) -> list[tuple[str, str, str]]:
    """Read new messages, apply keyword changes. Returns [(kind, arg, chat_id)]."""
    pending: list[tuple[str, str, str]] = []
    settings.approved_viewers = list(state.viewers)
    allowed = settings.allowed_chat_ids()
    for upd in get_updates(state.last_update_id + 1):
        state.last_update_id = max(state.last_update_id, upd["update_id"])
        msg = upd.get("message") or {}
        text = (msg.get("text") or "").strip()
        chat_id = str(msg.get("chat", {}).get("id", ""))
        contact = msg.get("contact") or {}
        if not chat_id or not (text or contact):
            continue
        if chat_id not in settings.allowed_chat_ids():
            sender = msg.get("from", {})
            name = " ".join(filter(None, [sender.get("first_name"), sender.get("last_name")])) or "unknown"
            username = f"@{sender['username']}" if sender.get("username") else "no username"
            phone = contact.get("phone_number")
            if phone:  # they chose to share their number
                send_telegram_message(
                    f"Access request update: {name} ({username}), chat ID {chat_id}, shared phone: +{phone.lstrip('+')}",
                    settings.owner_id(),
                )
                send_telegram_message("Thanks, your number was sent to the owner.", chat_id)
                continue
            send_telegram_message(
                "Sorry, you're not authorised to use this bot. "
                "Your request has been sent to the owner. If approved, you'll be able to use the bot.",
                chat_id,
                share_contact=True,
            )
            if chat_id not in state.requested and allowed:
                state.requested.add(chat_id)  # notify the owner only once per person
                send_telegram_message(
                    f"Access request: {name} ({username}) wants to use the bot.\n"
                    f"Chat ID: {chat_id}\n"
                    "Phone: not shared (Telegram doesn't reveal it unless they tap the share button)\n\n"
                    f"To approve, reply:  approve {chat_id}",
                    settings.owner_id(),
                )
            continue
        is_owner = chat_id == settings.owner_id()
        cmd = text.lstrip("/").split("@")[0].strip().lower() if text.startswith("/") else text.lower()
        if cmd in ("help", "start", "hi", "hello"):
            pending.append(("reply", HELP + (OWNER_HELP if is_owner else ""), chat_id))
        elif cmd in ("status", "watchlist", "check"):
            pending.append((cmd, "", chat_id))
        elif cmd.startswith(("find ", "search ")):
            term = cmd.split(" ", 1)[1].strip()
            if term:
                pending.append(("find", term, chat_id))
        elif cmd.startswith(("approve ", "remove ", "users")) and not is_owner:
            pending.append(("reply", "Only the owner can manage users.", chat_id))
        elif cmd.startswith("approve "):
            uid = cmd.split(" ", 1)[1].strip()
            if not uid.lstrip("-").isdigit():
                pending.append(("reply", "Usage: approve <chat id> (numbers only)", chat_id))
            elif uid in settings.allowed_chat_ids():
                pending.append(("reply", f"{uid} already has access.", chat_id))
            else:
                state.viewers.append(uid)
                settings.approved_viewers = list(state.viewers)
                send_telegram_message("You've been approved. You'll now get stock alerts. Send 'help' to see what you can do.", uid)
                pending.append(("reply", f"Approved {uid} as a viewer.", chat_id))
        elif cmd.startswith("remove "):
            uid = cmd.split(" ", 1)[1].strip()
            if uid in state.viewers:
                state.viewers.remove(uid)
                settings.approved_viewers = list(state.viewers)
                pending.append(("reply", f"Removed {uid}.", chat_id))
            else:
                pending.append(("reply", f"{uid} is not a viewer.", chat_id))
        elif cmd == "users":
            viewers = [v for v in settings.allowed_chat_ids() if v != settings.owner_id()]
            pending.append(("reply", f"Owner: {settings.owner_id()}\nViewers: {', '.join(viewers) or 'none'}", chat_id))
        elif cmd.startswith(("watch ", "unwatch ", "price")) and not is_owner:
            pending.append(("reply", "Only the owner can change the watch list or price limit. You can use status, watchlist, check and find.", chat_id))
        elif cmd == "price" or cmd.startswith("price "):
            raw_val = cmd[len("price"):].strip()
            if not raw_val:
                cur = f"RS. {state.price:,}" if state.price else "none"
                pending.append(("reply", f"Current price limit: {cur}\nUsage: price 5k  (or 'price off')", chat_id))
            else:
                try:
                    limit = parse_price_limit(raw_val)
                    state.price = limit
                    msg_txt = f"Price limit set to RS. {limit:,}." if limit else "Price limit cleared."
                    pending.append(("config_reply", msg_txt, chat_id))
                except ValueError:
                    pending.append(("reply", "Invalid price. Try: price 5000, price 5k, or price off", chat_id))
        elif cmd.startswith("watch "):
            raw_kws = [k.strip() for k in cmd[6:].split(",") if k.strip()]
            if not raw_kws:
                pending.append(("reply", "Usage: watch <keyword> (comma-separated allowed, or 'watch all')", chat_id))
            elif "all" in raw_kws:
                state.keywords = []
                pending.append(("config_reply", "Now watching ALL HMT watches.", chat_id))
            else:
                added = []
                for kw in raw_kws:
                    if kw not in state.keywords:
                        state.keywords.append(kw)
                        added.append(kw)
                if added:
                    pending.append((
                        "config_reply",
                        f"Added {', '.join(repr(k) for k in added)}. Watching: {', '.join(state.keywords)}",
                        chat_id,
                    ))
                else:
                    pending.append(("reply", f"Already watching. Watching: {', '.join(state.keywords)}", chat_id))
        elif cmd.startswith("unwatch "):
            raw_kws = [k.strip() for k in cmd[8:].split(",") if k.strip()]
            removed = [kw for kw in raw_kws if kw in state.keywords]
            for kw in removed:
                state.keywords.remove(kw)
            if removed:
                left = ", ".join(state.keywords) or "ALL watches"
                pending.append((
                    "config_reply",
                    f"Removed {', '.join(repr(k) for k in removed)}. Now watching: {left}",
                    chat_id,
                ))
            else:
                pending.append(("reply", f"{', '.join(repr(k) for k in raw_kws)} was not in your watch list.", chat_id))
        else:
            pending.append(("reply", "Unknown command. Send 'help'.", chat_id))
    return pending


def persist_and_verify_state(state: BotState, push_git: bool = False) -> bool:
    """Save state.json, verify on disk, and (in CI on watchlist changes) push immediately to origin/main."""
    try:
        state.save()
        saved = json.loads(state.path.read_text(encoding="utf-8"))
        if saved.get("keywords") != state.keywords or saved.get("price") != state.price:
            logger.error("state.json verification mismatch on disk")
            return False
        if push_git and os.getenv("GITHUB_ACTIONS", "").lower() == "true":
            raw_bytes = state.path.read_bytes()
            subprocess.run(["git", "fetch", "origin", "main"], check=True, capture_output=True, timeout=20)
            subprocess.run(["git", "reset", "--mixed", "origin/main"], check=True, capture_output=True, timeout=15)
            state.path.write_bytes(raw_bytes)
            subprocess.run(["git", "add", str(state.path)], check=True, capture_output=True, timeout=10)
            diff = subprocess.run(["git", "diff", "--staged", "--quiet"])
            if diff.returncode != 0:
                subprocess.run(
                    ["git", "commit", "-m", "Update watchlist state [skip ci]"],
                    check=True,
                    capture_output=True,
                    timeout=15,
                )
                subprocess.run(
                    ["git", "push", "origin", "HEAD:main"],
                    check=True,
                    capture_output=True,
                    timeout=25,
                )
        return True
    except Exception:
        logger.exception("Failed to persist/push state.json")
        return False


async def run_once(state: BotState, cache: dict, scrape_every: int) -> None:
    """Poll Telegram every tick; scrape HMT every scrape_every s or immediately on check/find/watch/price change."""
    prev_kws, prev_price = list(state.keywords), state.price
    pending = parse_commands(state)
    config_changed = (state.keywords != prev_kws) or (state.price != prev_price)

    if config_changed and prev_kws:
        # Clear stale notified_urls that weren't covered by prev_kws so newly-added keywords alert right away
        state.notified_urls = {
            u for u in state.notified_urls
            if any(all(tok in u.lower() for tok in kw.split()) for kw in prev_kws)
        }

    saved_ok = persist_and_verify_state(state, push_git=config_changed)
    if config_changed and not saved_ok:
        state.keywords, state.price = prev_kws, prev_price
        persist_and_verify_state(state, push_git=False)

    for kind, reply, chat_id in pending:
        if kind == "reply":
            send_telegram_message(reply, chat_id)
        elif kind == "config_reply":
            if saved_ok:
                send_telegram_message(reply, chat_id)
            else:
                send_telegram_message("⚠️ Failed to save watchlist update to state; please try again.", chat_id)

    deferred = [p for p in pending if p[0] not in ("reply", "config_reply")]
    needs_deep = any(p[0] == "find" for p in deferred)
    needs_fresh = (config_changed and saved_ok) or any(p[0] in ("check", "find") for p in deferred)
    now_m = time.monotonic()
    now_ist = datetime.now(IST)
    in_peak = cache["peak_start"] <= now_ist.hour < cache["peak_end"]
    if in_peak:
        effective_every = cache["peak_every"]
    elif now_m < cache["fast_until"]:
        effective_every = cache["fast_every"]
    else:
        effective_every = scrape_every
    due = (now_m - cache["last_scrape"]) >= effective_every

    if due or needs_fresh or not cache["watches"]:
        find_terms = [arg for kind, arg, _ in deferred if kind == "find"]
        search_kws = list(dict.fromkeys(find_terms + list(state.keywords)))
        if needs_deep and os.getenv("ENABLE_STORE", "0").strip().lower() in ("1", "true", "yes"):
            await fetch_store_watches(deep=True)
        watches = await fetch_all_watches(
            keywords=search_kws,
            full_scan=False,
            priority_urls=state.notified_urls,
            find_terms=find_terms,
        )
        cache["watches"] = watches
        cache["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        cache["last_scrape"] = time.monotonic()

        matched = filter_watches(watches, state.keywords, max_price=state.price)
        in_stock = [w for w in matched if w.in_stock]
        out_of_stock_urls = {w.url for w in watches if not w.in_stock}
        new = [w for w in in_stock if w.url not in state.notified_urls]

        prev_count = cache.get("last_in_stock_count")
        cache["last_in_stock_count"] = len(in_stock)
        if new or (prev_count is not None and len(in_stock) != prev_count):
            cache["fast_until"] = time.monotonic() + cache["fast_window"]
            logger.info(
                "Stock activity detected; fast scrape (%ds) active for %ds",
                cache["fast_every"],
                cache["fast_window"],
            )

        # Only forget items we actually fetched and saw out of stock
        # (uses all fetched watches so unwatched items still clear when they sell out)
        state.notified_urls -= out_of_stock_urls
        if config_changed:
            state.notified_urls -= ({w.url for w in watches} - {w.url for w in matched})
        if new and send_telegram_message(format_stock_alert(new)):
            state.notified_urls.update(w.url for w in new)
        state.save()
        logger.info("%d scraped, %d matching, %d in stock, %d new alerts, %d commands",
                    len(watches), len(matched), len(in_stock), len(new), len(pending))
    elif pending:
        logger.info("Handled %d commands (cached scrape from %s)", len(pending), cache["checked_at"])

    watches = cache["watches"]
    checked_at = cache["checked_at"]
    matched = filter_watches(watches, state.keywords, max_price=state.price)
    in_stock = [w for w in matched if w.in_stock]
    price_label = f" (max RS. {state.price:,})" if state.price else ""
    kw_str = (", ".join(state.keywords) or "ALL watches") + price_label

    for kind, arg, chat_id in deferred:
        if kind == "status":
            limit = 60
            reply = (f"Tracking: {kw_str}\nChecked at: {checked_at}\n"
                     f"In stock now: {len(in_stock)} of {len(matched)} matching\n\n"
                     + (format_listing(matched, limit=limit) if matched else "No watches currently match your criteria."))
            if len(matched) > limit:
                reply += f"\n\n...and {len(matched) - limit} more."
        elif kind == "watchlist":
            limit = 60
            reply = (f"Watchlist ({kw_str})\nChecked at: {checked_at}\n"
                     f"Tracking {len(matched)} watches ({len(in_stock)} in stock):\n\n"
                     + (format_listing(matched, limit=limit) if matched else "No watches currently match your watchlist."))
            if len(matched) > limit:
                reply += f"\n\n...and {len(matched) - limit} more."
        elif kind == "check":
            reply = format_stock_alert(in_stock[:10]) if in_stock else \
                f"Checked {len(watches)} watches. None matching ({kw_str}) in stock."
        elif kind == "find":
            hits = filter_watches(watches, [arg])
            reply = (f"Results for '{arg}' ({sum(w.in_stock for w in hits)} in stock of {len(hits)}):\n\n"
                     + format_listing(hits)) if hits else f"No watches found for '{arg}'."
        else:
            continue
        send_telegram_message(reply, chat_id)


async def main() -> None:
    """Run once, or poll Telegram every CHECK_EVERY s with adaptive SCRAPE_EVERY / SCRAPE_FAST_EVERY."""
    loop_seconds = int(os.getenv("LOOP_SECONDS", "0"))
    every = int(os.getenv("CHECK_EVERY", "10"))
    scrape_every = int(os.getenv("SCRAPE_EVERY", "60"))
    fast_every = int(os.getenv("SCRAPE_FAST_EVERY", "30"))
    fast_window = int(os.getenv("FAST_WINDOW_SECONDS", "300"))
    peak_every = int(os.getenv("PEAK_SCRAPE_EVERY", "15"))
    peak_start = int(os.getenv("PEAK_START_HOUR", "10"))
    peak_end = int(os.getenv("PEAK_END_HOUR", "12"))
    state = BotState(settings.state_file, settings.parsed_keywords(), settings.parsed_price())
    cache: dict = {
        "watches": [],
        "checked_at": "pending",
        "last_scrape": -1e9,
        "fast_every": fast_every,
        "fast_window": fast_window,
        "fast_until": -1e9,
        "peak_every": peak_every,
        "peak_start": peak_start,
        "peak_end": peak_end,
        "last_in_stock_count": None,
    }
    end = time.monotonic() + loop_seconds
    while True:
        started = time.monotonic()
        try:
            await run_once(state, cache, scrape_every)
        except BlockedError as exc:
            logger.error("Stopping job due to block/rate-limit: %s", exc)
            state.save()
            if settings.owner_id():
                send_telegram_message(
                    f"⚠️ Job stopped: {exc}\n\nIncrease SCRAPE_EVERY or check GitHub Actions logs.",
                    settings.owner_id(),
                )
            raise SystemExit(1)
        except Exception:
            logger.exception("Check failed")
        if started + every >= end:
            break
        await asyncio.sleep(max(0.0, every - (time.monotonic() - started)))


if __name__ == "__main__":
    asyncio.run(main())
