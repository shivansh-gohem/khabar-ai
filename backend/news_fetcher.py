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

import feedparser

async def _fetch_google_rss(category: str, limit: int) -> list[dict]:
    topic_map = {
        "ai": "AI OR Artificial Intelligence",
        "tech_biz": "Tech Startups OR Technology Business",
        "tech_policy": "Technology Policy OR Tech Regulation"
    }
    topic = topic_map.get(category, "Technology")
    import urllib.parse
    encoded_query = urllib.parse.quote(topic)
    url = f"https://news.google.com/rss/search?q={encoded_query}&hl=en-IN&gl=IN&ceid=IN:en"
    
    logger.info("Fetching RSS from %s", url)
    try:
        import asyncio
        feed = await asyncio.to_thread(feedparser.parse, url)
        articles = []
        seen = []
        for entry in feed.entries:
            title = entry.get("title", "")
            if " - " in title:
                title = title.rsplit(" - ", 1)[0]
                
            if title and not _is_duplicate(title, seen):
                seen.append(title)
                articles.append({
                    "title": title,
                    "description": "",
                    "source": "Google News RSS",
                    "pub_date": entry.get("published", "")
                })
                if len(articles) >= limit * 2:
                    break
        return articles
    except Exception as e:
        logger.warning(f"Google RSS fetch failed: {e}")
        return []

async def _fetch_newsdata(category: str, limit: int = 12) -> list[dict]:
    api_key = get_settings().NEWSDATA_API_KEY
    import urllib.parse
    topic_map = {
        "ai": "AI OR Artificial Intelligence OR Machine Learning",
        "tech_biz": "Tech Startups OR Technology Business",
        "tech_policy": "Technology Policy OR Tech Regulation"
    }
    query = urllib.parse.quote(topic_map.get(category, "Technology"))
    url = f"https://newsdata.io/api/1/news?apikey={api_key}&language=en,hi&category=technology&q={query}"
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
        logger.warning(f"NewsData fetch failed for category '{category}': {repr(e)}")
        
    return articles

async def _fetch_newsapi(category: str, limit: int = 12) -> list[dict]:
    api_key = get_settings().NEWSAPI_KEY
    if not api_key:
        return []
        
    import urllib.parse
    topic_map = {
        "ai": "AI OR Artificial Intelligence",
        "tech_biz": "Tech Startups OR Technology Business",
        "tech_policy": "Technology Policy OR Tech Regulation"
    }
    query = urllib.parse.quote(topic_map.get(category, "Technology"))
    url = f"https://newsapi.org/v2/everything?q={query}&language=en&sortBy=publishedAt&apiKey={api_key}"
    articles = []
    seen_titles = []
    
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                data = resp.json()
                for r in data.get("articles", []):
                    title = r.get("title", "").strip()
                    desc = r.get("description", "") or r.get("content", "")
                    desc = desc.strip() if desc else ""
                    
                    if " - " in title:
                        title = title.rsplit(" - ", 1)[0]
                        
                    if not title or len(title) < 10:
                        continue
                        
                    if not _is_duplicate(title, seen_titles):
                        seen_titles.append(title)
                        articles.append({
                            "title": title,
                            "description": desc[:500],
                            "source": r.get("source", {}).get("name", "NewsAPI"),
                            "pub_date": r.get("publishedAt", "")
                        })
            else:
                logger.warning(f"NewsAPI returned {resp.status_code}: {resp.text}")
    except Exception as e:
        logger.warning(f"NewsAPI fetch failed for category '{category}': {repr(e)}")
        
    return articles

async def _aggregate_category(category: str, limit: int) -> list[dict]:
    import asyncio as _aio
    
    results = await _aio.gather(
        _fetch_newsdata(category, limit),
        _fetch_newsapi(category, limit),
        _fetch_google_rss(category, limit)
    )
    
    aggregated = []
    seen_titles = []
    
    # Interleave results to get a mix of sources
    max_len = max(len(r) for r in results) if results else 0
    for i in range(max_len):
        for result_list in results:
            if i < len(result_list):
                article = result_list[i]
                if not _is_duplicate(article["title"], seen_titles):
                    seen_titles.append(article["title"])
                    aggregated.append(article)
                    
    filtered = _filter_sensitive(aggregated)
    return filtered[:limit]


async def fetch_ai_news() -> list[dict]:
    """Fetch top AI Breakthroughs headlines."""
    articles = await _aggregate_category(category="ai", limit=12)
    logger.info("AI news: %d articles fetched", len(articles))
    return articles

async def fetch_tech_biz_news() -> list[dict]:
    """Fetch top Tech Startups & Business headlines."""
    articles = await _aggregate_category(category="tech_biz", limit=10)
    logger.info("Tech Biz news: %d articles fetched", len(articles))
    return articles

async def fetch_tech_policy_news() -> list[dict]:
    """Fetch top Tech Policy headlines."""
    articles = await _aggregate_category(category="tech_policy", limit=10)
    logger.info("Tech Policy news: %d articles fetched", len(articles))
    return articles

async def fetch_all_news() -> dict[str, list[dict]]:
    import asyncio as _aio

    ai_news, tech_biz, tech_policy = await _aio.gather(
        fetch_ai_news(),
        fetch_tech_biz_news(),
        fetch_tech_policy_news(),
    )

    # Cross-dedup
    ai_titles = [a["title"] for a in ai_news]
    tech_biz = [a for a in tech_biz if not _is_duplicate(a["title"], ai_titles)]
    tech_policy = [a for a in tech_policy if not _is_duplicate(a["title"], ai_titles + [i["title"] for i in tech_biz])]

    total = len(ai_news) + len(tech_biz) + len(tech_policy)
    logger.info("fetch_all_news: ai=%d, biz=%d, policy=%d (total=%d)",
        len(ai_news), len(tech_biz), len(tech_policy), total)
        
    return {
        "ai": ai_news,
        "tech_biz": tech_biz,
        "tech_policy": tech_policy,
    }


