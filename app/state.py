import json
from pathlib import Path


class BotState:
    """Persists keywords, notified URLs and the Telegram update offset between runs."""

    def __init__(self, path: str, default_keywords: list[str]) -> None:
        self.path = Path(path)
        self.keywords: list[str] = list(default_keywords)  # empty list = watch all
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
            self.keywords = [str(k).lower() for k in data["keywords"]]
        self.notified_urls = {str(u) for u in data.get("notified_urls", [])}
        self.last_update_id = int(data.get("last_update_id", 0))
        self.viewers = [str(x) for x in data.get("viewers", [])]
        self.requested = {str(x) for x in data.get("requested", [])}

    def save(self) -> None:
        payload = {
            "keywords": self.keywords,
            "notified_urls": sorted(self.notified_urls),
            "last_update_id": self.last_update_id,
            "viewers": self.viewers,
            "requested": sorted(self.requested),
        }
        text = json.dumps(payload, indent=2) + "\n"
        if not self.path.exists() or self.path.read_text(encoding="utf-8") != text:
            self.path.write_text(text, encoding="utf-8")
