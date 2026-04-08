"""
Reliable multi-source news fetcher for Khabar AI.

Key features:
1. Sends proper User-Agent headers (Google blocks bare requests)
2. Handles renamed cities (Hoshangabad -> Narmadapuram etc.)
3. Strips publisher names from RSS titles ("- Dainik Bhaskar" removed)
4. Uses OR queries for broader coverage (city OR district)
5. State-level fallback when city news < 3 articles
6. Works for ANY district in India via pincode lookup
7. Fuzzy deduplication to prevent near-duplicate articles
8. Date/freshness filtering to only include recent news
"""

import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Cross-day dedup — track recently used article titles per city
# ---------------------------------------------------------------------------

_RECENT_TITLES_DIR = Path(__file__).parent / ".cache" / "recent_titles"


def _load_recent_titles(city: str) -> list[str]:
    """Load titles delivered in the last 2 days for a city."""
    path = _RECENT_TITLES_DIR / f"{city.lower().replace(' ', '_')}.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        # Only keep entries from last 2 days
        cutoff = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        recent = [entry["title"] for entry in data if entry.get("date", "") >= cutoff]
        return recent
    except Exception as e:
        logger.warning("Failed to load recent titles for %s: %s", city, e)
        return []


def _save_recent_titles(city: str, titles: list[str]) -> None:
    """Save today's article titles for cross-day dedup."""
    _RECENT_TITLES_DIR.mkdir(parents=True, exist_ok=True)
    path = _RECENT_TITLES_DIR / f"{city.lower().replace(' ', '_')}.json"

    now_iso = datetime.now(timezone.utc).isoformat()
    # Load existing entries and merge
    existing: list[dict] = []
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            existing = []

    # Only keep entries from last 2 days
    cutoff = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    existing = [e for e in existing if e.get("date", "") >= cutoff]

    # Add today's titles
    for t in titles:
        existing.append({"title": t, "date": now_iso})

    try:
        path.write_text(json.dumps(existing, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.warning("Failed to save recent titles for %s: %s", city, e)

# ---------------------------------------------------------------------------
# Browser-like headers — Google / news sites block bare requests
# ---------------------------------------------------------------------------

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
    "Accept-Language": "hi-IN,hi;q=0.9,en-IN;q=0.8,en;q=0.7",
}

# ---------------------------------------------------------------------------
# City aliases — handle official renames so searches actually return results
# ---------------------------------------------------------------------------

CITY_ALIASES: dict[str, list[str]] = {
    "Hoshangabad": ["Narmadapuram", "Hoshangabad"],
    "Allahabad": ["Prayagraj", "Allahabad"],
    "Baroda": ["Vadodara", "Baroda"],
    "Bombay": ["Mumbai", "Bombay"],
    "Calcutta": ["Kolkata", "Calcutta"],
    "Madras": ["Chennai", "Madras"],
    "Bangalore": ["Bengaluru", "Bangalore"],
    "Poona": ["Pune", "Poona"],
    "Trivandrum": ["Thiruvananthapuram", "Trivandrum"],
    "Cochin": ["Kochi", "Cochin"],
    "Simla": ["Shimla", "Simla"],
    "Benares": ["Varanasi", "Benares"],
    "Cawnpore": ["Kanpur", "Cawnpore"],
    "Pondicherry": ["Puducherry", "Pondicherry"],
    "Orissa": ["Odisha", "Orissa"],
    "Gurgaon": ["Gurugram", "Gurgaon"],
}


def _get_search_names(city: str) -> list[str]:
    """Return a list of name variants to search for a city."""
    for old_name, variants in CITY_ALIASES.items():
        if city.lower() == old_name.lower() or city.lower() in [v.lower() for v in variants]:
            return variants
    return [city]


def _clean_html(text: str) -> str:
    """Strip HTML tags from RSS descriptions."""
    return re.sub(r"<[^>]+>", "", text).strip()


# ---------------------------------------------------------------------------
# Fuzzy deduplication — catch near-duplicate articles about same event
# ---------------------------------------------------------------------------

def _tokenize(text: str) -> set[str]:
    """Tokenize text into a set of lowercase words (3+ chars), stripping stopwords."""
    # Common Hindi/English stopwords to ignore
    _STOPWORDS = {
        "the", "and", "for", "that", "this", "with", "from", "has", "have", "was",
        "are", "been", "will", "would", "could", "should", "not", "but", "its",
        "his", "her", "they", "them", "their", "our", "your", "you", "all",
        "can", "had", "she", "him", "who", "get", "got", "also", "just",
        "than", "then", "now", "how", "out", "new", "news", "said", "says",
        "after", "about", "over", "more", "into", "very", "when", "what",
        "aaj", "hai", "hain", "mein", "par", "kar", "aur", "yeh", "woh",
        "iske", "uske", "apne", "kiya", "kiye", "raha", "rahe", "gaya",
        "gayi", "hona", "karna", "jaana", "aana", "liye", "saath", "baad",
        "pehle", "abhi", "bhi", "nahi", "toh", "lekin", "agar",
        "local", "district", "khabar", "today",
    }
    words = re.findall(r"[\w\u0900-\u097F]{3,}", text.lower())
    return {w for w in words if w not in _STOPWORDS}


def _jaccard_similarity(a: set[str], b: set[str]) -> float:
    """Compute Jaccard similarity between two token sets."""
    if not a or not b:
        return 0.0
    intersection = a & b
    union = a | b
    return len(intersection) / len(union) if union else 0.0


def _is_duplicate(new_title: str, existing_titles: list[str], threshold: float = 0.45) -> bool:
    """
    Check if new_title is a near-duplicate of any existing title.
    
    Uses Jaccard similarity on tokenized words. Threshold of 0.45 catches
    rewording of the same story while allowing genuinely different stories through.
    Also checks substring containment for very similar headlines.
    """
    new_tokens = _tokenize(new_title)
    new_lower = new_title.lower().strip()
    
    for existing in existing_titles:
        existing_lower = existing.lower().strip()
        
        # Exact match (existing behavior)
        if new_lower == existing_lower:
            return True
        
        # Substring containment — one headline contains most of the other
        if len(new_lower) > 15 and len(existing_lower) > 15:
            shorter = new_lower if len(new_lower) <= len(existing_lower) else existing_lower
            longer = existing_lower if len(new_lower) <= len(existing_lower) else new_lower
            if shorter in longer:
                return True
        
        # Jaccard similarity on tokens
        existing_tokens = _tokenize(existing)
        similarity = _jaccard_similarity(new_tokens, existing_tokens)
        if similarity >= threshold:
            return True
    
    return False


# ---------------------------------------------------------------------------
# Date/freshness filtering — only include recent articles
# ---------------------------------------------------------------------------

_IST = timezone(timedelta(hours=5, minutes=30))


def _parse_pub_date(pub_date_str: str) -> datetime | None:
    """Parse RFC 2822 pub_date from RSS into a datetime."""
    if not pub_date_str:
        return None
    try:
        return parsedate_to_datetime(pub_date_str)
    except Exception:
        pass
    # Try ISO format (DuckDuckGo sometimes uses this)
    try:
        return datetime.fromisoformat(pub_date_str.replace("Z", "+00:00"))
    except Exception:
        return None


def _is_recent(pub_date_str: str, max_hours: int = 48) -> bool:
    """
    Check if an article is recent (within max_hours).
    
    Returns True if:
    - The article was published within the last max_hours hours
    - The pub_date is unparseable (give benefit of the doubt)
    """
    dt = _parse_pub_date(pub_date_str)
    if dt is None:
        return True  # Can't parse → assume recent
    
    now = datetime.now(timezone.utc)
    age = now - dt
    return age <= timedelta(hours=max_hours)


def _clean_title(raw_title: str) -> str:
    """
    Strip publisher name from Google News RSS titles.

    Google News appends " - Dainik Bhaskar" or " - Navbharat Times" etc.
    to every headline. This chops it off.

    Examples:
        "तेज हवा चली - Dainik Bhaskar" → "तेज हवा चली"
        "Fire in shop - NDTV" → "Fire in shop"
    """
    # Split on last " - " and keep only the news part
    cleaned = raw_title.rsplit(" - ", 1)[0].strip()
    # Also handle " | " separator used by some sources
    cleaned = cleaned.rsplit(" | ", 1)[0].strip()
    return cleaned if cleaned else raw_title


# ---------------------------------------------------------------------------
# Source name stripping — aggressively remove publisher names from text
# ---------------------------------------------------------------------------

_SOURCE_NAMES = [
    # Hindi newspapers
    "Dainik Bhaskar", "दैनिक भास्कर", "Navbharat Times", "नवभारत टाइम्स",
    "Amar Ujala", "अमर उजाला", "Patrika", "पत्रिका", "Jagran", "Dainik Jagran",
    "दैनिक जागरण", "जागरण", "Hindustan", "हिन्दुस्तान", "Nai Dunia", "नई दुनिया",
    "Punjab Kesari", "Prabhat Khabar", "प्रभात खबर", "Rajasthan Patrika",
    # English newspapers / channels
    "NDTV", "Times of India", "TOI", "Hindustan Times", "HT",
    "India Today", "The Hindu", "Indian Express", "The Indian Express",
    "News18", "ABP News", "ABP", "Zee News", "Zee", "Republic",
    "Firstpost", "Scroll", "The Wire", "The Quint", "Mint", "LiveMint",
    "Business Standard", "Economic Times", "ET", "Deccan Herald",
    "Tribune", "The Tribune", "Mid-Day", "DNA", "IANS", "PTI", "ANI",
    "Outlook", "Outlook India", "BBC Hindi", "BBC",
    # Digital / TV
    "TV9", "Aaj Tak", "आज तक", "ABP Live", "News Nation",
    "India TV", "इंडिया टीवी", "Lallantop", "लल्लनटॉप",
    "Moneycontrol", "CNBC", "CNBC TV18", "Oneindia",
]

# Pre-compile a regex for fast matching (case-insensitive)
_SOURCE_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(name) for name in _SOURCE_NAMES) + r")\b",
    re.IGNORECASE,
)


def _strip_source_names(text: str) -> str:
    """
    Aggressively strip publisher / newspaper names from text.

    Applied to both titles AND descriptions so that source names
    never leak into the LLM prompt or spoken audio.
    """
    if not text:
        return text
    cleaned = _SOURCE_PATTERN.sub("", text)
    # Collapse multiple spaces left behind
    cleaned = re.sub(r"  +", " ", cleaned).strip()
    # Remove leading/trailing punctuation artefacts (e.g. ", " or " - " left over)
    cleaned = re.sub(r"^[\s,|\-–—:]+", "", cleaned).strip()
    cleaned = re.sub(r"[\s,|\-–—:]+$", "", cleaned).strip()
    return cleaned if cleaned else text


# ---------------------------------------------------------------------------
# Google News RSS fetcher — with proper headers
# ---------------------------------------------------------------------------

async def _fetch_google_rss(query: str) -> list[dict]:
    """Fetch articles from Google News RSS with browser-like headers."""
    articles: list[dict] = []
    encoded = quote(query)

    # Try both Hindi and English feeds
    urls = [
        f"https://news.google.com/rss/search?q={encoded}&hl=hi&gl=IN&ceid=IN:hi",
        f"https://news.google.com/rss/search?q={encoded}&hl=en-IN&gl=IN&ceid=IN:en",
    ]

    async with httpx.AsyncClient(timeout=15, headers=HEADERS, follow_redirects=True) as client:
        for url in urls:
            try:
                resp = await client.get(url)
                if resp.status_code != 200:
                    logger.warning("Google RSS %d for query: %s", resp.status_code, query)
                    continue

                if len(resp.text) < 500:
                    logger.warning("Google RSS response too short for: %s", query)
                    continue

                root = ET.fromstring(resp.content)
                for item in root.findall(".//item")[:10]:
                    raw_title = item.findtext("title", "").strip()
                    title = _clean_title(raw_title)  # Strip publisher suffix
                    title = _strip_source_names(title)  # Strip embedded names
                    desc = _clean_html(item.findtext("description", ""))[:300]
                    desc = _strip_source_names(desc)  # Strip source from desc
                    source = item.findtext("source", "News").strip()
                    pub_date = item.findtext("pubDate", "")

                    if title and len(title) > 10:  # Skip very short/empty titles
                        # Skip stale articles (older than 48 hours)
                        if not _is_recent(pub_date, max_hours=48):
                            logger.debug("Skipping stale article: %s", title[:60])
                            continue
                        articles.append({
                            "title": title,
                            "description": desc,
                            "source": source,
                            "pub_date": pub_date,
                        })

                if articles:
                    logger.info("Google RSS: %d articles for '%s'", len(articles), query)
                    break  # Got results from first URL, skip second

            except ET.ParseError as e:
                logger.warning("RSS XML parse error for %s: %s", query, e)
            except Exception as e:
                logger.warning("Google RSS failed for %s: %s", query, e)

    return articles


# ---------------------------------------------------------------------------
# DuckDuckGo fetcher — with error handling for rate limiting
# ---------------------------------------------------------------------------

async def _fetch_duckduckgo(query: str) -> list[dict]:
    """Fetch news from DuckDuckGo with rate-limit protection."""
    articles: list[dict] = []
    try:
        from duckduckgo_search import DDGS
        ddg = DDGS()
        results = ddg.news(query, max_results=8)
        for r in results:
            raw_title = r.get("title", "").strip()
            title = _clean_title(raw_title)  # Strip publisher suffix
            title = _strip_source_names(title)  # Strip embedded names
            pub_date = r.get("date", "")
            if title and len(title) > 10:
                # Skip stale articles (older than 48 hours)
                if not _is_recent(pub_date, max_hours=48):
                    logger.debug("DDG: Skipping stale article: %s", title[:60])
                    continue
                desc = _strip_source_names(r.get("body", "")[:300])
                articles.append({
                    "title": title,
                    "description": desc,
                    "source": r.get("source", "News"),
                    "pub_date": pub_date,
                })
        logger.info("DuckDuckGo: %d articles for '%s'", len(articles), query)
    except Exception as e:
        logger.warning("DuckDuckGo failed for '%s': %s", query, e)
    return articles


# ---------------------------------------------------------------------------
# Main entry point — multi-query, multi-source, deduped
# ---------------------------------------------------------------------------

async def fetch_news_for_city(city: str, state: str) -> list[dict]:
    """
    Fetch news articles for a city using multiple sources and query variations.

    Works for ANY district in India — the city/district comes from
    pincode lookup, so no hardcoding needed. Scales to 700+ districts.

    Handles:
    - City renames (Hoshangabad -> Narmadapuram)
    - OR queries for broader coverage
    - Publisher name stripping from titles
    - Google RSS + DuckDuckGo with proper headers
    - State-level fallback when city news < 3 articles (tagged as state-level)
    - Fuzzy deduplication (Jaccard similarity + substring containment)
    - Date/freshness filtering (only articles from last 48 hours)
    - Cross-day deduplication (avoids repeating yesterday's stories)

    Returns:
        List of up to 6 article dicts with 'title', 'description', 'source'.
    """
    all_articles: list[dict] = []

    # Pre-seed seen_titles with articles from the last 2 days (cross-day dedup)
    previous_titles = _load_recent_titles(city)
    seen_titles: list[str] = list(previous_titles)
    if previous_titles:
        logger.info("Cross-day dedup: loaded %d previous titles for %s", len(previous_titles), city)

    search_names = _get_search_names(city)

    # Build query variations — use OR for broader coverage
    queries: list[str] = []

    # OR query combining all name variants (most effective)
    or_names = " OR ".join(search_names)
    queries.append(f"{or_names} local news today")
    queries.append(f"{or_names} news today")

    # Individual name queries
    for name in search_names:
        queries.append(f"{name} {state} news today")
        queries.append(f"{name} district news today")
        queries.append(f"{name} khabar aaj")

    # Dedupe queries while preserving order
    queries = list(dict.fromkeys(queries))

    # --- Fetch from all queries until we have enough ---
    for query in queries:
        logger.info("Searching: '%s'", query)

        # Google RSS (primary)
        rss_articles = await _fetch_google_rss(query)
        for a in rss_articles:
            if not _is_duplicate(a["title"], seen_titles):
                seen_titles.append(a["title"])
                all_articles.append(a)
            else:
                logger.debug("Dedup: skipped near-duplicate: %s", a["title"][:60])

        # DuckDuckGo (secondary — only if RSS didn't give enough)
        if len(all_articles) < 3:
            ddg_articles = await _fetch_duckduckgo(query)
            for a in ddg_articles:
                if not _is_duplicate(a["title"], seen_titles):
                    seen_titles.append(a["title"])
                    all_articles.append(a)
                else:
                    logger.debug("Dedup DDG: skipped near-duplicate: %s", a["title"][:60])

        if len(all_articles) >= 6:
            logger.info("Got %d articles for %s -- enough!", len(all_articles), city)
            break

    # --- State-level fallback if city news < 3 ---
    if len(all_articles) < 3:
        logger.info(
            "Only %d articles for %s -- adding state news from %s",
            len(all_articles), city, state,
        )
        state_queries = [
            f"{state} local news today",
            f"{state} district news today",
            f"{state} India latest news today",
        ]
        for sq in state_queries:
            state_articles = await _fetch_google_rss(sq)
            for a in state_articles:
                if not _is_duplicate(a["title"], seen_titles):
                    seen_titles.append(a["title"])
                    # Tag state-level articles so the LLM knows they're regional
                    a["is_state_level"] = True
                    all_articles.append(a)
                else:
                    logger.debug("Dedup state: skipped near-duplicate: %s", a["title"][:60])
            if len(all_articles) >= 10:
                break

    # --- Filter out sensitive/disturbing content ---
    all_articles = _filter_sensitive(all_articles)

    final = all_articles[:6]

    # Save today's titles for cross-day dedup tomorrow
    new_titles = [a["title"] for a in final]
    if new_titles:
        _save_recent_titles(city, new_titles)

    logger.info(
        "Final: %d articles for %s (after dedup + freshness + sensitive filtering)",
        len(final), city,
    )
    return final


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
    """
    Filter out sensitive/disturbing stories (suicide, murder, rape etc.)
    that are inappropriate for a cheerful morning news bulletin.
    """
    filtered = []
    for a in articles:
        combined = (a["title"] + " " + a.get("description", "")).lower()
        is_sensitive = any(kw.lower() in combined for kw in SENSITIVE_KEYWORDS)
        if is_sensitive:
            logger.info("Filtered sensitive article: %s", a["title"][:60])
        else:
            filtered.append(a)

    # If filtering removed too many, keep at least the non-sensitive ones
    if len(filtered) < 2 and len(articles) > 0:
        logger.warning("Too many articles filtered — keeping %d of %d", len(filtered), len(articles))

    return filtered


# ---------------------------------------------------------------------------
# Weather fetcher — free, no API key needed
# ---------------------------------------------------------------------------

async def fetch_weather(city: str) -> str:
    """
    Fetch current weather for a city using wttr.in (free, no API key).

    Returns a short weather string like "Partly Cloudy, 34°C"
    or empty string on failure.
    """
    try:
        safe_city = city.replace(" ", "+")
        url = f"https://wttr.in/{safe_city}?format=%C,+%t&lang=hi"
        async with httpx.AsyncClient(timeout=8, headers=HEADERS) as client:
            resp = await client.get(url)
            if resp.status_code == 200 and len(resp.text) < 100:
                weather = resp.text.strip()
                logger.info("Weather for %s: %s", city, weather)
                return weather
    except Exception as e:
        logger.warning("Weather fetch failed for %s: %s", city, e)
    return ""
