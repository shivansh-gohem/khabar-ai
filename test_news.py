"""Quick test for news_fetcher.py — run with: python3 test_news.py"""
import asyncio
import logging
from news_fetcher import fetch_news_for_city

logging.basicConfig(level=logging.INFO, format="%(name)s | %(message)s")

async def test():
    city, state = "Hoshangabad", "Madhya Pradesh"
    print(f"\nFetching news for {city}, {state}...")
    print("=" * 60)
    articles = await fetch_news_for_city(city, state)
    print("=" * 60)
    print(f"\nTotal articles: {len(articles)}")
    for i, a in enumerate(articles, 1):
        print(f"\n{i}. [{a.get('source', '')}] {a['title']}")
        desc = a.get("description", "")
        if desc:
            print(f"   {desc[:120]}")

    if not articles:
        print("\n⚠️  NO ARTICLES FOUND — check network connectivity and headers")
    else:
        print(f"\n✅ Success! Got {len(articles)} articles")

asyncio.run(test())
