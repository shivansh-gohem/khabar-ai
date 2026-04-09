"""
APScheduler-based daily delivery scheduler for Khabar AI.

Prime-time national broadcast:
8:30 AM IST  → Generate ONE national broadcast (audio + script)
9:00 AM IST  → Deliver cached broadcast to ALL registered users
"""

import asyncio
import logging
from datetime import date, datetime, timezone, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from database import async_session, User, UserStatus, CityCache, DeliveryLog, DeliveryStatus
from agent import run_news_pipeline
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

IST = timezone(timedelta(hours=5, minutes=30))

# National cache key — single broadcast for everyone
NATIONAL_CACHE_KEY = "NATIONAL"

# Will be injected at startup from main.py
_bot_instance = None


def set_bot(bot) -> None:
    """Inject the Telegram bot instance for sending messages."""
    global _bot_instance
    _bot_instance = bot


# ---------------------------------------------------------------------------
# 8:30 AM — Generate ONE national broadcast cache
# ---------------------------------------------------------------------------

async def generate_national_cache() -> None:
    """Generate the national prime-time broadcast (script + audio)."""
    logger.info("=== Starting national broadcast generation ===")
    today = date.today()

    # Check if already cached today
    async with async_session() as session:
        existing = await session.execute(
            select(CityCache)
            .where(CityCache.city == NATIONAL_CACHE_KEY)
            .where(CityCache.cache_date == today)
        )
        if existing.scalar_one_or_none():
            logger.info("National broadcast already cached for today")
            return

    try:
        # Run the prime-time pipeline
        script, audio_path = await run_news_pipeline()

        # Store in cache
        async with async_session() as session:
            cache_entry = CityCache(
                city=NATIONAL_CACHE_KEY,
                state="INDIA",
                script=script,
                audio_path=audio_path,
                cache_date=today,
            )
            session.add(cache_entry)
            await session.commit()
            logger.info(
                "National broadcast cached (%s, %d words)",
                "audio" if audio_path else "text-only",
                len(script.split()),
            )

    except Exception as e:
        logger.error("Failed to generate national broadcast: %s", e, exc_info=True)

    logger.info("=== National broadcast generation complete ===")


# ---------------------------------------------------------------------------
# 9:00 AM — Deliver to all users
# ---------------------------------------------------------------------------

async def _deliver_to_user(chat_id: int, cache: CityCache) -> None:
    """Deliver cached national broadcast to a single user."""
    if _bot_instance is None:
        logger.error("Bot instance not set — cannot deliver to %d", chat_id)
        return

    status = DeliveryStatus.SUCCESS
    error_msg = None

    try:
        if cache.audio_path:
            with open(cache.audio_path, "rb") as audio_file:
                await _bot_instance.send_voice(
                    chat_id=chat_id,
                    voice=audio_file,
                    caption="🎙️ Khabar Superfast — Aaj ki Top 30 khabrein!",
                )
        else:
            await _bot_instance.send_message(
                chat_id=chat_id,
                text=f"🎙️ *Khabar Superfast:*\n\n{cache.script}",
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

        # Retry once after delay
        try:
            await asyncio.sleep(settings.RETRY_DELAY_SECONDS)
            if cache.audio_path:
                with open(cache.audio_path, "rb") as audio_file:
                    await _bot_instance.send_voice(
                        chat_id=chat_id,
                        voice=audio_file,
                        caption="🎙️ Khabar Superfast — Aaj ki Top 30 khabrein!",
                    )
            else:
                await _bot_instance.send_message(
                    chat_id=chat_id,
                    text=f"🎙️ *Khabar Superfast:*\n\n{cache.script}",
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
                city=NATIONAL_CACHE_KEY,
                status=status,
                error=error_msg,
            )
            session.add(log_entry)
            await session.commit()
    except SQLAlchemyError as db_err:
        logger.error("Failed to log delivery for chat_id=%d: %s", chat_id, db_err)


async def deliver_to_all_users() -> None:
    """Deliver the national broadcast to all registered users."""
    logger.info("=== Starting 9 AM national delivery ===")
    today = date.today()

    # Fetch the national cache
    async with async_session() as session:
        cache_result = await session.execute(
            select(CityCache)
            .where(CityCache.city == NATIONAL_CACHE_KEY)
            .where(CityCache.cache_date == today)
        )
        cache = cache_result.scalar_one_or_none()

    if cache is None:
        # Generate on-the-fly if cache is missing
        logger.warning("No national cache — generating now")
        try:
            script, audio_path = await run_news_pipeline()
            async with async_session() as session:
                cache = CityCache(
                    city=NATIONAL_CACHE_KEY,
                    state="INDIA",
                    script=script,
                    audio_path=audio_path,
                    cache_date=today,
                )
                session.add(cache)
                await session.commit()
                await session.refresh(cache)
        except Exception as e:
            logger.error("On-the-fly generation failed: %s", e)
            return

    # Get all registered users
    async with async_session() as session:
        result = await session.execute(
            select(User)
            .where(User.status == UserStatus.REGISTERED)
        )
        users = result.scalars().all()

    logger.info("Delivering national broadcast to %d users", len(users))

    # Deliver to all concurrently
    tasks = [_deliver_to_user(user.chat_id, cache) for user in users]
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)

    logger.info("=== 9 AM national delivery complete ===")


# ---------------------------------------------------------------------------
# Scheduler setup
# ---------------------------------------------------------------------------

scheduler = AsyncIOScheduler(timezone=IST)


def start_scheduler() -> None:
    """Configure and start the APScheduler."""
    # 8:30 AM IST — national broadcast generation
    scheduler.add_job(
        generate_national_cache,
        CronTrigger(
            hour=settings.CACHE_GENERATION_HOUR,
            minute=settings.CACHE_GENERATION_MINUTE,
            timezone=IST,
        ),
        id="generate_national_cache",
        name="Generate national broadcast",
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
        name="Deliver national broadcast",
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
