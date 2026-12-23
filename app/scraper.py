import asyncio
import logging
import re
from dataclasses import dataclass
import httpx
from bs4 import BeautifulSoup

HMT_ALL_PRODUCTS_URL = "https://www.hmtwatches.in/all_product"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}


@dataclass(frozen=True)
class WatchItem:
    """Represents a watch listing parsed from HMT Watches."""

    title: str
    price: str
    url: str
    in_stock: bool
    source: str = "hmtwatches.in"


def parse_hmt_products(html: str) -> list[WatchItem]:
    """Parse product cards from the HMT all_product HTML page."""
    soup = BeautifulSoup(html, "html.parser")
    items: list[WatchItem] = []
    seen_urls: set[str] = set()

    for card in soup.select("div.bc_p_item"):
        name_link = card.select_one("a.bc_p_name")
        if not name_link:
            continue

        url = (name_link.get("href") or "").strip()
        if not url.startswith("http"):
            continue
        if url in seen_urls:
            continue
        seen_urls.add(url)

        title = " ".join(name_link.get_text(" ", strip=True).split())
        price_el = card.select_one("div.bc_p_detail > p")
        price = " ".join(price_el.get_text(" ", strip=True).split()) if price_el else "N/A"

        card_text = card.get_text(" ", strip=True).lower()
        card_html = str(card).lower()
        has_out_of_stock = bool(card.select_one(".outofstock")) or "out of stock" in card_text
        has_add_to_cart = "add to cart" in card_html

        in_stock = (not has_out_of_stock) and has_add_to_cart
        items.append(WatchItem(title=title, price=price, url=url, in_stock=in_stock))

    return items


def filter_watches(watches: list[WatchItem], keywords: list[str]) -> list[WatchItem]:
    """Filter watches by keyword list; an empty list matches all watches."""
    if not keywords:
        return watches
    return [
        w
        for w in watches
        if any(kw in w.title.lower() or kw in w.url.lower() for kw in keywords)
    ]


async def fetch_hmt_watches(timeout: float = 20.0) -> list[WatchItem]:
    """Fetch and parse all watch listings from HMT Watches."""
    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=timeout) as client:
        resp = await client.get(HMT_ALL_PRODUCTS_URL)
        resp.raise_for_status()
        return parse_hmt_products(resp.text)


# ---------------- hmtwatches.store ----------------
STORE_BASE = "https://www.hmtwatches.store"
STORE_PAT = re.compile(
    r'"primaryProductId":"([0-9a-f-]+)".*?"sku":"[0-9a-f-]+".*?"name":"([^"]*)"'
    r'.*?"discountedPrice":(\d+).*?"inStock":(true|false)',
    re.S,
)
_store_pool: dict[str, WatchItem] = {}  # product id -> latest known item
_store_cursor = 0
STORE_PAGES_PER_CHECK = 3  # extra product pages fetched per check (round-robin)
logger = logging.getLogger(__name__)


def parse_store_products(html: str) -> dict[str, WatchItem]:
    """Parse product data embedded in a hmtwatches.store page."""
    text = html.replace('\\"', '"')
    found: dict[str, WatchItem] = {}
    for m in STORE_PAT.finditer(text):
        pid, name, price, in_stock = m.groups()
        found[pid] = WatchItem(
            title=name.replace("\\u0026", "&"),
            price=f"Rs. {int(price):,}",
            url=f"{STORE_BASE}/product/{pid}",
            in_stock=in_stock == "true",
            source="hmtwatches.store",
        )
    return found


async def fetch_store_watches(timeout: float = 25.0, deep: bool = False) -> list[WatchItem]:
    """Home page + product pages. Deep (or first call): crawl until no new products are found."""
    global _store_cursor
    deep = deep or not _store_pool
    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=timeout) as client:
        async def fetch(urls: list[str]) -> None:
            results = await asyncio.gather(*[client.get(u) for u in urls], return_exceptions=True)
            for r in results:
                if not isinstance(r, Exception) and r.status_code == 200:
                    _store_pool.update(parse_store_products(r.text))

        await fetch([STORE_BASE + "/"])
        if deep:
            visited: set[str] = set()
            for _ in range(4):
                todo = [p for p in sorted(_store_pool) if p not in visited][:8]
                if not todo:
                    break
                visited.update(todo)
                await fetch([f"{STORE_BASE}/product/{p}" for p in todo])
        else:
            ids = sorted(_store_pool)
            await fetch([
                f"{STORE_BASE}/product/{ids[(_store_cursor + i) % len(ids)]}"
                for i in range(min(STORE_PAGES_PER_CHECK, len(ids)))
            ])
            _store_cursor += STORE_PAGES_PER_CHECK
    return list(_store_pool.values())


async def fetch_all_watches() -> list[WatchItem]:
    """Fetch from both sites; one site failing does not block the other."""
    results = await asyncio.gather(fetch_hmt_watches(), fetch_store_watches(), return_exceptions=True)
    items: list[WatchItem] = []
    for name, r in zip(("hmtwatches.in", "hmtwatches.store"), results):
        if isinstance(r, Exception):
            logger.error("Fetching %s failed: %r", name, r)
        else:
            items.extend(r)
    if all(isinstance(r, Exception) for r in results):
        raise RuntimeError("Both sites failed")
    return items
