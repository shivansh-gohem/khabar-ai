import asyncio
from news_fetcher import fetch_all_news
import json

async def main():
    res = await fetch_all_news()
    print(json.dumps(res, indent=2))

if __name__ == "__main__":
    asyncio.run(main())
