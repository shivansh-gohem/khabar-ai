import asyncio
from database import async_session, CityCache, engine
from sqlalchemy import delete

async def clear():
    async with async_session() as session:
        await session.execute(delete(CityCache))
        await session.commit()
    print("Cache cleared.")

asyncio.run(clear())
