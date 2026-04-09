import asyncio
import httpx
from config import get_settings

async def main():
    settings = get_settings()
    api_key = settings.NEWSDATA_API_KEY
    url = f"https://newsdata.io/api/1/news?apikey={api_key}&country=in&language=en&category=politics,business"
    async with httpx.AsyncClient() as client:
        resp = await client.get(url)
        print("Status", resp.status_code)
        if resp.status_code == 200:
            data = resp.json()
            print("Total", data.get("totalResults"))
            for article in data.get("results", [])[:2]:
                print(article.get("title"))
                print(article.get("description"))

asyncio.run(main())
