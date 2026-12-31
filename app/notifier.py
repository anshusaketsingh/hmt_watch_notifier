import logging
import httpx
from app.config import settings
from app.scraper import WatchItem

logger = logging.getLogger(__name__)

MAX_CHARS = 4000


def format_stock_alert(watches: list[WatchItem]) -> str:
    """Format in-stock watches into a readable alert (hmtwatches.in first)."""
    ordered = sorted(watches, key=lambda w: (w.source != "hmtwatches.in", w.title))
    lines = [f"HMT Watch Alert ({len(ordered)} available):"]
    for idx, watch in enumerate(ordered, start=1):
        qty = f" | Stock: {watch.stock_qty}" if watch.stock_qty is not None else ""
        lines.append(f"{idx}. {watch.title} [{watch.source}]\n   Price: {watch.price}{qty}\n   {watch.url}")
    return "\n\n".join(lines)


def format_listing(watches: list[WatchItem], limit: int = 40) -> str:
    """List watches with stock status and links (in-stock first, then .in before .store)."""
    ordered = sorted(watches, key=lambda w: (not w.in_stock, w.source != "hmtwatches.in", w.title))[:limit]
    lines = []
    for w in ordered:
        if w.in_stock:
            mark = f"IN STOCK: {w.stock_qty}" if w.stock_qty is not None else "IN STOCK"
        else:
            mark = "out of stock"
        lines.append(f"{'✅' if w.in_stock else '❌'} {w.title} - {w.price} ({mark}, {w.source})\n{w.url}")
    return "\n\n".join(lines)


def _send_one(chat_id: str, body: str, share_contact: bool = False) -> bool:
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    for i in range(0, len(body), MAX_CHARS):
        payload: dict = {"chat_id": chat_id, "text": body[i : i + MAX_CHARS]}
        if share_contact:
            payload["reply_markup"] = {
                "keyboard": [[{"text": "Share my phone number (optional)", "request_contact": True}]],
                "one_time_keyboard": True,
                "resize_keyboard": True,
            }
        r = httpx.post(url, json=payload, timeout=20)
        if r.status_code != 200:
            logger.error("Telegram send to %s failed: %s", chat_id, r.text)
            return False
    return True


def send_telegram_message(body: str, chat_id: str | None = None, share_contact: bool = False) -> bool:
    """Send to one chat, or broadcast to all allowed chats. True if at least one send worked."""
    targets = [chat_id] if chat_id else settings.allowed_chat_ids()
    if not (settings.telegram_bot_token and targets):
        logger.warning("Telegram not configured; skipping send. Message:\n%s", body)
        return False
    return any([_send_one(t, body, share_contact) for t in targets])


def get_updates(offset: int) -> list[dict]:
    """Fetch unread Telegram messages (non-blocking)."""
    if not settings.telegram_bot_token:
        return []
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/getUpdates"
    r = httpx.get(url, params={"offset": offset, "timeout": 0}, timeout=20)
    return r.json().get("result", []) if r.status_code == 200 else []
