import asyncio
import logging
from news_fetcher import fetch_all_news
from agent import run_news_pipeline

logging.basicConfig(level=logging.INFO)

async def test_fetcher():
    print("=== Testing News Fetcher ===")
    try:
        news = await fetch_all_news()
        print(f"AI Breakthroughs: {len(news['ai'])}")
        print(f"Tech Biz: {len(news['tech_biz'])}")
        print(f"Tech Policy: {len(news['tech_policy'])}")
    except Exception as e:
        print(f"Fetcher failed: {e}")

async def test_llm_pipeline():
    print("=== Testing LLM Pipeline ===")
    try:
        script = await run_news_pipeline()
        print("Generated Script:")
        print(script)
    except Exception as e:
        print(f"Pipeline failed: {e}")

async def main():
    await test_fetcher()
    # We will test the LLM pipeline only if needed, as it costs API credits
    # await test_llm_pipeline()

if __name__ == "__main__":
    asyncio.run(main())
