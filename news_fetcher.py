"""
Enterprise multi-source news fetcher for Khabar AI via Newsdata.io API.

Targets ~30 headlines across 3 categories.
"""

import json
import logging
from datetime import datetime, timedelta, timezone

import httpx
from config import get_settings

logger = logging.getLogger(__name__)

def _is_duplicate(new_title: str, existing_titles: list[str]) -> bool:
    """Check if new_title is a substring or exactly matches an existing title."""
    new_lower = new_title.lower().strip()
    
    for existing in existing_titles:
        existing_lower = existing.lower().strip()
        if new_lower == existing_lower:
            return True
        if len(new_lower) > 15 and len(existing_lower) > 15:
            shorter = new_lower if len(new_lower) <= len(existing_lower) else existing_lower
            longer = existing_lower if len(new_lower) <= len(existing_lower) else new_lower
            if shorter in longer:
                return True
    
    return False

# ---------------------------------------------------------------------------
# Content filter — remove inappropriate news for morning bulletin
# ---------------------------------------------------------------------------

SENSITIVE_KEYWORDS = [
    # Hindi
    "आत्महत्या", "सुसाइड", "लाश", "हत्या", "बलात्कार",
    "फांसी", "फंदे", "मर्डर", "रेप",
    # English
    "suicide", "murder", "rape", "hanging", "self-harm",
    "killed herself", "killed himself",
]

def _filter_sensitive(articles: list[dict]) -> list[dict]:
    """Filter out sensitive/disturbing stories."""
    filtered = []
    for a in articles:
        combined = (a["title"] + " " + a.get("description", "")).lower()
        if not any(kw.lower() in combined for kw in SENSITIVE_KEYWORDS):
            filtered.append(a)
        else:
            logger.info("Filtered sensitive article: %s", a["title"][:60])
    return filtered

# ---------------------------------------------------------------------------
# Category fetchers via NewsData.io
# ---------------------------------------------------------------------------

async def _fetch_newsdata(category: str, limit: int = 12) -> list[dict]:
    api_key = get_settings().NEWSDATA_API_KEY
    url = f"https://newsdata.io/api/1/news?apikey={api_key}&country=in&language=en,hi&category={category}"
    articles = []
    seen_titles = []
    
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("results", [])
                for r in results:
                    title = r.get("title", "").strip()
                    desc = r.get("description", "") or r.get("content", "")
                    # Ensure description isn't None
                    desc = desc.strip() if desc else ""
                    
                    if not title or len(title) < 10:
                        continue
                        
                    if not _is_duplicate(title, seen_titles):
                        seen_titles.append(title)
                        articles.append({
                            "title": title,
                            "description": desc[:500],  # Keep description short
                            "source": r.get("source_id", "News"),
                            "pub_date": r.get("pubDate", "")
                        })
            else:
                logger.warning(f"NewsData API returned {resp.status_code}: {resp.text}")
    except Exception as e:
        logger.warning(f"NewsData fetch failed for category '{category}': {e}")
        
    filtered = _filter_sensitive(articles)
    return filtered[:limit]


async def fetch_national_news() -> list[dict]:
    """Fetch top India national headlines."""
    articles = await _fetch_newsdata(category="politics,business,top", limit=12)
    logger.info("National news: %d articles fetched", len(articles))
    return articles

async def fetch_international_news() -> list[dict]:
    """Fetch top global / geopolitics headlines."""
    articles = await _fetch_newsdata(category="world", limit=10)
    logger.info("International news: %d articles fetched", len(articles))
    return articles

async def fetch_sports_news() -> list[dict]:
    """Fetch top sports headlines."""
    articles = await _fetch_newsdata(category="sports", limit=10)
    logger.info("Sports news: %d articles fetched", len(articles))
    return articles

async def fetch_all_news() -> dict[str, list[dict]]:
    import asyncio as _aio

    national, international, sports = await _aio.gather(
        fetch_national_news(),
        fetch_international_news(),
        fetch_sports_news(),
    )

    # Cross-dedup
    national_titles = [a["title"] for a in national]
    international = [a for a in international if not _is_duplicate(a["title"], national_titles)]
    sports = [a for a in sports if not _is_duplicate(a["title"], national_titles + [i["title"] for i in international])]

    total = len(national) + len(international) + len(sports)
    logger.info("fetch_all_news: national=%d, intl=%d, sports=%d (total=%d)",
        len(national), len(international), len(sports), total)
        
    return {
        "national": national,
        "international": international,
        "sports": sports,
    }

async def fetch_weather(city: str) -> str:
    """Fetch current weather for a city using wttr.in (free, no API key)."""
    try:
        safe_city = city.replace(" ", "+")
        url = f"https://wttr.in/{safe_city}?format=%C,+%t&lang=hi"
        async with httpx.AsyncClient(timeout=8) as client:
            resp = await client.get(url)
            if resp.status_code == 200 and len(resp.text) < 100:
                weather = resp.text.strip()
                logger.info("Weather for %s: %s", city, weather)
                return weather
    except Exception as e:
        logger.warning("Weather fetch failed for %s: %s", city, e)
    return ""
