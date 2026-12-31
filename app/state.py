import json
from pathlib import Path


class BotState:
    """Persists keywords, notified URLs and the Telegram update offset between runs."""

    def __init__(self, path: str, default_keywords: list[str], default_price: int | None = None) -> None:
        self.path = Path(path)
        self.keywords: list[str] = list(default_keywords)  # empty list = watch all
        self.price: int | None = default_price  # optional upper price cap (INR); None = no limit
        self.notified_urls: set[str] = set()
        self.last_update_id: int = 0
        self.viewers: list[str] = []  # viewers approved via chat by the owner
        self.requested: set[str] = set()  # chat IDs already reported to the owner
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        if isinstance(data.get("keywords"), list):
            normalized: list[str] = []
            for item in data["keywords"]:
                for part in str(item).split(","):
                    kw = part.strip().lower()
                    if kw and kw not in normalized:
                        normalized.append(kw)
            self.keywords = normalized
        if "price" in data:
            p = data.get("price")
            self.price = int(p) if isinstance(p, (int, float)) and p > 0 else None
        self.notified_urls = {str(u) for u in data.get("notified_urls", [])}
        self.last_update_id = int(data.get("last_update_id", 0))
        self.viewers = [str(x) for x in data.get("viewers", [])]
        self.requested = {str(x) for x in data.get("requested", [])}

    def save(self) -> None:
        payload = {
            "keywords": self.keywords,
            "price": self.price,
            "notified_urls": sorted(self.notified_urls),
            "last_update_id": self.last_update_id,
            "viewers": self.viewers,
            "requested": sorted(self.requested),
        }
        text = json.dumps(payload, indent=2) + "\n"
        if not self.path.exists() or self.path.read_text(encoding="utf-8") != text:
            self.path.write_text(text, encoding="utf-8")
