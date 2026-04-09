import asyncio
from sqlalchemy import select, delete
from database import async_session, CityCache

async def test():
    async with async_session() as session:
        res = await session.execute(select(CityCache))
        caches = res.scalars().all()
        for c in caches:
            print(f"Found cache: {c.city} on {c.cache_date} with audio {c.audio_path}")
        
        await session.execute(delete(CityCache))
        await session.commit()
        print("Deleted all.")

asyncio.run(test())
