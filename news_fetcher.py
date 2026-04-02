"""
Reliable multi-source news fetcher for Khabar AI.

Key features:
1. Sends proper User-Agent headers (Google blocks bare requests)
2. Handles renamed cities (Hoshangabad -> Narmadapuram etc.)
3. Strips publisher names from RSS titles ("- Dainik Bhaskar" removed)
4. Uses OR queries for broader coverage (city OR district)
5. State-level fallback when city news < 3 articles
6. Works for ANY district in India via pincode lookup
"""

import logging
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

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
                    title = _clean_title(raw_title)  # Strip publisher name
                    desc = _clean_html(item.findtext("description", ""))[:300]
                    source = item.findtext("source", "News").strip()
                    pub_date = item.findtext("pubDate", "")

                    if title and len(title) > 10:  # Skip very short/empty titles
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
            title = _clean_title(raw_title)  # Strip publisher name
            if title and len(title) > 10:
                articles.append({
                    "title": title,
                    "description": r.get("body", "")[:300],
                    "source": r.get("source", "News"),
                    "pub_date": r.get("date", ""),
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
    - State-level fallback when city news < 3 articles
    - Deduplication by cleaned title

    Returns:
        List of up to 7 article dicts with 'title', 'description', 'source'.
    """
    all_articles: list[dict] = []
    seen_titles: set[str] = set()

    search_names = _get_search_names(city)

    # Build query variations — use OR for broader coverage
    queries: list[str] = []

    # OR query combining all name variants (most effective)
    or_names = " OR ".join(search_names)
    queries.append(f"{or_names} local news")
    queries.append(f"{or_names} news today")

    # Individual name queries
    for name in search_names:
        queries.append(f"{name} {state} news")
        queries.append(f"{name} district news")
        queries.append(f"{name} khabar aaj")

    # Dedupe queries while preserving order
    queries = list(dict.fromkeys(queries))

    # --- Fetch from all queries until we have enough ---
    for query in queries:
        logger.info("Searching: '%s'", query)

        # Google RSS (primary)
        rss_articles = await _fetch_google_rss(query)
        for a in rss_articles:
            clean = a["title"].lower().strip()
            if clean not in seen_titles:
                seen_titles.add(clean)
                all_articles.append(a)

        # DuckDuckGo (secondary — only if RSS didn't give enough)
        if len(all_articles) < 5:
            ddg_articles = await _fetch_duckduckgo(query)
            for a in ddg_articles:
                clean = a["title"].lower().strip()
                if clean not in seen_titles:
                    seen_titles.add(clean)
                    all_articles.append(a)

        if len(all_articles) >= 7:
            logger.info("Got %d articles for %s -- enough!", len(all_articles), city)
            break

    # --- State-level fallback if city news < 5 ---
    if len(all_articles) < 5:
        logger.info(
            "Only %d articles for %s -- adding state news from %s",
            len(all_articles), city, state,
        )
        state_queries = [
            f"{state} local news today",
            f"{state} district news",
            f"{state} India latest news",
        ]
        for sq in state_queries:
            state_articles = await _fetch_google_rss(sq)
            for a in state_articles:
                clean = a["title"].lower().strip()
                if clean not in seen_titles:
                    seen_titles.add(clean)
                    all_articles.append(a)
            if len(all_articles) >= 7:
                break

    # --- Filter out sensitive/disturbing content ---
    all_articles = _filter_sensitive(all_articles)

    final = all_articles[:7]
    logger.info(
        "Final: %d articles for %s (after filtering)",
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
