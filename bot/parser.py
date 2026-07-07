import json
import logging
import re
import random
import asyncio
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from curl_cffi.requests import AsyncSession


logger = logging.getLogger(__name__)

ITEM_ID_PATTERN = re.compile(r"_(\d+)$")
FINGERPRINTS = [
    "chrome110", "chrome116", "chrome120",
    "chrome123", "chrome124",
]

HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "DNT": "1",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

SCRIPTS_BLOCK = {"капча", "captcha", "доступ ограничен", "ip заблокирован", "403 forbidden"}


def extract_item_id(url: str) -> str | None:
    match = ITEM_ID_PATTERN.search(url)
    return match.group(1) if match else None


def is_avito_search_url(url: str) -> bool:
    return "avito.ru" in url and len(url) > 20


def normalize_url(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme:
        url = "https://" + url
    return url


class AvitoParser:
    def __init__(self, proxy: str = ""):
        self.proxy = proxy
        self.session = None

    async def _get_session(self) -> AsyncSession:
        if self.session is None:
            kwargs = {"headers": dict(HEADERS)}
            if self.proxy:
                kwargs["proxies"] = {"http": self.proxy, "https": self.proxy}
            self.session = AsyncSession(**kwargs)
        return self.session

    async def fetch_page(self, url: str, retries: int = 3) -> str | None:
        for attempt in range(retries):
            try:
                fp = random.choice(FINGERPRINTS)
                session = await self._get_session()
                resp = await session.get(
                    url,
                    impersonate=fp,
                    timeout=30,
                    allow_redirects=True,
                )
                if resp.status_code == 429:
                    wait = 5 * (attempt + 1)
                    logger.warning("429 rate limit, waiting %ds", wait)
                    await asyncio.sleep(wait)
                    continue
                if resp.status_code == 200:
                    return resp.text
                logger.warning("HTTP %d on attempt %d", resp.status_code, attempt + 1)
            except Exception as e:
                logger.warning("Fetch error attempt %d: %s", attempt + 1, e)
            if attempt < retries - 1:
                await asyncio.sleep(2 ** attempt + random.uniform(0, 1))
        return None

    def _parse_from_json(self, html: str) -> list[dict] | None:
        try:
            soup = BeautifulSoup(html, "html.parser")
            tag = soup.find("script", id="__NEXT_DATA__", type="application/json")
            if not tag:
                return None
            data = json.loads(tag.string)
            catalog = (
                data.get("props", {})
                .get("pageProps", {})
                .get("catalog", {})
                or data.get("props", {})
                .get("pageProps", {})
                .get("initialState", {})
                .get("catalog", {})
            )
            if not catalog:
                return None

            raw_items = catalog.get("items", [])
            if not raw_items:
                raw_items = catalog.get("list", [])

            items = []
            seen = set()
            for raw in raw_items:
                if isinstance(raw, str):
                    continue
                item_id = str(raw.get("id", ""))
                if not item_id or item_id in seen:
                    continue
                seen.add(item_id)

                url_path = raw.get("urlPath", "")
                if url_path.startswith("/"):
                    url_path = "https://www.avito.ru" + url_path

                price_obj = raw.get("price", {}) or {}
                if isinstance(price_obj, dict):
                    amount = price_obj.get("amount", "")
                    currency = price_obj.get("currency", "₽")
                    price_str = f"{amount} {currency}" if amount else "Цена не указана"
                else:
                    price_str = str(price_obj)

                images = raw.get("images", [])
                img_src = ""
                if images and isinstance(images, list):
                    first = images[0]
                    img_src = first.get("url", "") if isinstance(first, dict) else str(first)

                title = raw.get("title", "") or raw.get("name", "Без названия")
                address = raw.get("address", "") or raw.get("location", {}).get("address", "")

                items.append({
                    "id": item_id,
                    "title": title,
                    "price": price_str,
                    "address": address,
                    "url": url_path,
                    "image": img_src,
                })
            return items if items else None
        except Exception as e:
            logger.debug("JSON parse error: %s", e)
            return None

    def _parse_from_html(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        items = []
        seen = set()

        divs = (soup.select('[data-marker*="item"]')
                or soup.select('[class*="iva-item-root"]')
                or soup.select('[class*="iva-item"]'))

        for div in divs:
            link = div.select_one("a[href*='avito.ru']") or div.select_one("a[itemprop='url']")
            if not link:
                continue

            href = link.get("href", "")
            if href.startswith("/"):
                href = "https://www.avito.ru" + href

            item_id = extract_item_id(href)
            if not item_id or item_id in seen:
                continue
            seen.add(item_id)

            t = div.select_one("[itemprop='name']") or div.select_one("h3") or div.select_one("[data-marker*='title']")
            p = div.select_one("[itemprop='price']") or div.select_one("[data-marker*='price']")
            a = div.select_one("[class*='address']") or div.select_one("[data-marker*='address']")
            img = div.select_one("img[itemprop='image']") or div.select_one("img[data-marker*='img']") or div.select_one("img")

            items.append({
                "id": item_id,
                "title": t.get_text(strip=True) if t else "Без названия",
                "price": p.get_text(strip=True) if p else "Цена не указана",
                "address": a.get_text(strip=True) if a else "",
                "url": href,
                "image": img.get("src", "") or img.get("data-src", "") if img else "",
            })

        return items

    def _is_blocked(self, html: str) -> bool:
        soup = BeautifulSoup(html, "html.parser")
        body = soup.find("body")
        body_text = body.get_text(strip=True) if body else ""
        if not body_text or len(body_text) < 200:
            return True
        lower = body_text.lower()
        return any(w in lower for w in SCRIPTS_BLOCK)

    async def parse_listings(self, url: str) -> list[dict]:
        html = await self.fetch_page(url)
        if not html:
            logger.warning("No HTML received for %s", url[:60])
            return []

        if self._is_blocked(html):
            logger.warning("Blocked/captcha on %s", url[:60])
            return []

        items = self._parse_from_json(html)
        if items is not None:
            logger.info("Parsed %d items via __NEXT_DATA__", len(items))
            return items

        items = self._parse_from_html(html)
        logger.info("Parsed %d items via HTML fallback", len(items))
        return items

    async def close(self):
        if self.session:
            await self.session.close()
