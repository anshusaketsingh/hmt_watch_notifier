from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""  # owner (master) chat ID
    approved_viewers: list[str] = []  # viewers approved via chat (loaded from state.json at runtime)

    watch_keywords: str = "kohinoor,janata,tareeq,stellar"
    price: str = ""  # optional upper price limit (INR), blank = no limit
    state_file: str = "state.json"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    def owner_id(self) -> str:
        return self.telegram_chat_id.split(",")[0].strip()

    def allowed_chat_ids(self) -> list[str]:
        """Owner first, then viewers (deduplicated)."""
        ids = [self.owner_id()] if self.owner_id() else []
        return ids + [v for v in self.approved_viewers if v not in ids]

    def parsed_price(self) -> int | None:
        raw = self.price.strip().lower().replace(",", "").replace("₹", "").replace("rs.", "").replace("rs", "").strip()
        if not raw or raw in ("0", "off", "none", "clear"):
            return None
        if raw.endswith("k"):
            val = float(raw[:-1]) * 1000
        else:
            val = float(raw)
        return int(val) if val > 0 else None

    def parsed_keywords(self) -> list[str]:
        """Return normalized lowercase watch keywords, or empty list for all."""
        raw = [kw.strip().lower() for kw in self.watch_keywords.split(",") if kw.strip()]
        if not raw or "all" in raw:
            return []
        return raw


settings = Settings()
