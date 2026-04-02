"""
APScheduler-based daily delivery scheduler for Khabar AI.

8:30 AM IST  → Generate audio for each UNIQUE city
9:00 AM IST  → Deliver cached audio to ALL registered users concurrently
"""

import asyncio
import logging
from datetime import date, datetime, timezone, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select, distinct
from sqlalchemy.exc import SQLAlchemyError

from database import async_session, User, UserStatus, CityCache, DeliveryLog, DeliveryStatus
from agent import run_news_pipeline
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

IST = timezone(timedelta(hours=5, minutes=30))

# Will be injected at startup from main.py
_bot_instance = None


def set_bot(bot) -> None:
    """Inject the Telegram bot instance for sending messages."""
    global _bot_instance
    _bot_instance = bot


# ---------------------------------------------------------------------------
# 8:30 AM — Generate cached audio per unique city
# ---------------------------------------------------------------------------

async def generate_city_caches() -> None:
    """Generate news scripts + audio for every unique city with registered users."""
    logger.info("=== Starting city cache generation ===")
    today = date.today()

    async with async_session() as session:
        # Get unique (city, state) pairs for active users
        result = await session.execute(
            select(distinct(User.city), User.state)
            .where(User.status == UserStatus.REGISTERED)
            .where(User.city.isnot(None))
        )
        cities = result.all()

    logger.info("Found %d unique cities to generate", len(cities))

    for city, state in cities:
        try:
            # Check if already cached today
            async with async_session() as session:
                existing = await session.execute(
                    select(CityCache)
                    .where(CityCache.city == city)
                    .where(CityCache.cache_date == today)
                )
                if existing.scalar_one_or_none():
                    logger.info("Cache already exists for %s today", city)
                    continue

            # Run the news pipeline
            script, audio_path = await run_news_pipeline(city, state)

            # Store in cache
            async with async_session() as session:
                cache_entry = CityCache(
                    city=city,
                    state=state,
                    script=script,
                    audio_path=audio_path,
                    cache_date=today,
                )
                session.add(cache_entry)
                await session.commit()
                logger.info("Cached news for %s (%s)", city, "audio" if audio_path else "text-only")

        except Exception as e:
            logger.error("Failed to generate cache for %s: %s", city, e, exc_info=True)

    logger.info("=== City cache generation complete ===")


# ---------------------------------------------------------------------------
# 9:00 AM — Deliver to all users
# ---------------------------------------------------------------------------

async def _deliver_to_user(chat_id: int, city: str, cache: CityCache) -> None:
    """Deliver cached audio (or text fallback) to a single user."""
    if _bot_instance is None:
        logger.error("Bot instance not set — cannot deliver to %d", chat_id)
        return

    status = DeliveryStatus.SUCCESS
    error_msg = None

    try:
        if cache.audio_path:
            # Send voice note
            with open(cache.audio_path, "rb") as audio_file:
                await _bot_instance.send_voice(
                    chat_id=chat_id,
                    voice=audio_file,
                    caption=f"🎙️ {city} ki aaj ki Top 5 khabrein!",
                )
        else:
            # Text fallback if TTS failed
            await _bot_instance.send_message(
                chat_id=chat_id,
                text=f"🎙️ *Khabar AI — {city}*\n\n{cache.script}",
                parse_mode="Markdown",
            )

        # Update last_delivered
        async with async_session() as session:
            user = await session.get(User, chat_id)
            if user:
                user.last_delivered = datetime.now(IST)
                await session.commit()

    except Exception as e:
        status = DeliveryStatus.FAILED
        error_msg = str(e)[:500]
        logger.error("Delivery failed for chat_id=%d: %s", chat_id, e)

        # Schedule retry after 5 minutes
        try:
            await asyncio.sleep(settings.RETRY_DELAY_SECONDS)
            if cache.audio_path:
                with open(cache.audio_path, "rb") as audio_file:
                    await _bot_instance.send_voice(
                        chat_id=chat_id,
                        voice=audio_file,
                        caption=f"🎙️ {city} ki aaj ki Top 5 khabrein!",
                    )
            else:
                await _bot_instance.send_message(
                    chat_id=chat_id,
                    text=f"🎙️ *Khabar AI — {city}*\n\n{cache.script}",
                    parse_mode="Markdown",
                )
            status = DeliveryStatus.SUCCESS
            error_msg = None
            logger.info("Retry succeeded for chat_id=%d", chat_id)
        except Exception as retry_err:
            status = DeliveryStatus.FAILED
            error_msg = f"Retry failed: {retry_err}"
            logger.error("Retry also failed for chat_id=%d: %s", chat_id, retry_err)

    # Log delivery
    try:
        async with async_session() as session:
            log_entry = DeliveryLog(
                chat_id=chat_id,
                city=city,
                status=status,
                error=error_msg,
            )
            session.add(log_entry)
            await session.commit()
    except SQLAlchemyError as db_err:
        logger.error("Failed to log delivery for chat_id=%d: %s", chat_id, db_err)


async def deliver_to_all_users() -> None:
    """Deliver cached audio to all registered users concurrently."""
    logger.info("=== Starting 9 AM delivery ===")
    today = date.today()

    async with async_session() as session:
        # Get all registered users
        result = await session.execute(
            select(User)
            .where(User.status == UserStatus.REGISTERED)
            .where(User.city.isnot(None))
        )
        users = result.scalars().all()

    logger.info("Delivering to %d users", len(users))

    # Group deliveries by city for efficiency
    tasks = []
    for user in users:
        # Fetch cache for this user's city
        async with async_session() as session:
            cache_result = await session.execute(
                select(CityCache)
                .where(CityCache.city == user.city)
                .where(CityCache.cache_date == today)
            )
            cache = cache_result.scalar_one_or_none()

        if cache is None:
            # Generate on-the-fly if cache is missing
            logger.warning("No cache for %s — generating now", user.city)
            try:
                script, audio_path = await run_news_pipeline(user.city, user.state)
                async with async_session() as session:
                    cache = CityCache(
                        city=user.city,
                        state=user.state,
                        script=script,
                        audio_path=audio_path,
                        cache_date=today,
                    )
                    session.add(cache)
                    await session.commit()
                    await session.refresh(cache)
            except Exception as e:
                logger.error("On-the-fly generation failed for %s: %s", user.city, e)
                continue

        tasks.append(_deliver_to_user(user.chat_id, user.city, cache))

    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)

    logger.info("=== 9 AM delivery complete ===")


# ---------------------------------------------------------------------------
# Scheduler setup
# ---------------------------------------------------------------------------

scheduler = AsyncIOScheduler(timezone=IST)


def start_scheduler() -> None:
    """Configure and start the APScheduler."""
    # 8:30 AM IST — cache generation
    scheduler.add_job(
        generate_city_caches,
        CronTrigger(
            hour=settings.CACHE_GENERATION_HOUR,
            minute=settings.CACHE_GENERATION_MINUTE,
            timezone=IST,
        ),
        id="generate_caches",
        name="Generate city caches",
        replace_existing=True,
    )

    # 9:00 AM IST — delivery
    scheduler.add_job(
        deliver_to_all_users,
        CronTrigger(
            hour=settings.DELIVERY_HOUR,
            minute=settings.DELIVERY_MINUTE,
            timezone=IST,
        ),
        id="deliver_news",
        name="Deliver news to users",
        replace_existing=True,
    )

    scheduler.start()
    logger.info(
        "Scheduler started — cache at %02d:%02d, delivery at %02d:%02d IST",
        settings.CACHE_GENERATION_HOUR,
        settings.CACHE_GENERATION_MINUTE,
        settings.DELIVERY_HOUR,
        settings.DELIVERY_MINUTE,
    )


def stop_scheduler() -> None:
    """Gracefully shut down the scheduler."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
