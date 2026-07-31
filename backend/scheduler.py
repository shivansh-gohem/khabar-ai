"""
APScheduler-based daily delivery scheduler for Khabar AI.

Prime-time AI & Tech news broadcast:
8:30 AM IST  → Generate ONE AI news broadcast (script)
9:00 AM IST  → Deliver cached broadcast to ALL registered users
"""

import asyncio
import logging
from datetime import date, datetime, timezone, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from database import (
    async_session,
    User,
    UserStatus,
    DeliveryLog,
    DeliveryStatus,
    DailyBrief,
)
from agent import run_news_pipeline
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

IST = timezone(timedelta(hours=5, minutes=30))

# AI News cache key — single broadcast for everyone
NATIONAL_CACHE_KEY = "AI_NEWS"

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
    """Generate the AI news prime-time broadcast (script)."""
    logger.info("=== Starting AI news broadcast generation ===")
    today = date.today()

    # Check if already cached today
    async with async_session() as session:
        existing = await session.execute(
            select(DailyBrief)
            .where(DailyBrief.broadcast_type == NATIONAL_CACHE_KEY)
            .where(DailyBrief.cache_date == today)
        )
        if existing.scalar_one_or_none():
            logger.info("AI news broadcast already cached for today")
            return

    try:
        # Run the prime-time pipeline
        script = await run_news_pipeline()

        # Store in cache
        async with async_session() as session:
            cache_entry = DailyBrief(
                broadcast_type=NATIONAL_CACHE_KEY,
                script=script,
                cache_date=today,
            )
            session.add(cache_entry)
            await session.commit()
            logger.info(
                "AI news broadcast cached (%d words)",
                len(script.split()),
            )

    except Exception as e:
        logger.error("Failed to generate AI news broadcast: %s", e, exc_info=True)

    logger.info("=== AI news broadcast generation complete ===")


# ---------------------------------------------------------------------------
# 9:00 AM — Deliver to all users
# ---------------------------------------------------------------------------

async def _deliver_to_user(chat_id: int, cache: DailyBrief) -> None:
    """Deliver a generated broadcast to a single user with retry logic."""
    if _bot_instance is None:
        logger.error("Bot instance not set — cannot deliver to %d", chat_id)
        return

    status = DeliveryStatus.SUCCESS
    error_msg = None

    try:
        if cache.script:
            paragraphs = cache.script.split("\n\n")
            chunk = ""
            for p in paragraphs:
                if len(chunk) + len(p) + 2 > 4000:
                    await _bot_instance.send_message(chat_id=chat_id, text=chunk.strip(), parse_mode="Markdown")
                    chunk = p + "\n\n"
                else:
                    chunk += p + "\n\n"
            if chunk.strip():
                await _bot_instance.send_message(chat_id=chat_id, text=chunk.strip(), parse_mode="Markdown")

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
            if cache.script:
                paragraphs = cache.script.split("\n\n")
                chunk = ""
                for p in paragraphs:
                    if len(chunk) + len(p) + 2 > 4000:
                        await _bot_instance.send_message(chat_id=chat_id, text=chunk.strip(), parse_mode="Markdown")
                        chunk = p + "\n\n"
                    else:
                        chunk += p + "\n\n"
                if chunk.strip():
                    await _bot_instance.send_message(chat_id=chat_id, text=chunk.strip(), parse_mode="Markdown")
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
    """Deliver the AI news broadcast to all registered users."""
    logger.info("=== Starting 9 AM AI news delivery ===")
    today = date.today()

    # 2. Get today's AI news cache
    async with async_session() as session:
        cache_result = await session.execute(
            select(DailyBrief)
            .where(DailyBrief.broadcast_type == NATIONAL_CACHE_KEY)
            .where(DailyBrief.cache_date == today)
        )
        cache = cache_result.scalar_one_or_none()

    if not cache or not cache.script:
        # Generate on-the-fly if cache is missing
        logger.warning("No AI news cache — generating now")
        try:
            script = await run_news_pipeline()
            async with async_session() as session:
                cache = DailyBrief(
                    broadcast_type=NATIONAL_CACHE_KEY,
                    script=script,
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

    logger.info("Delivering AI news broadcast to %d users", len(users))

    # Deliver to all concurrently
    tasks = [_deliver_to_user(user.chat_id, cache) for user in users]
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)

    logger.info("=== 9 AM AI news delivery complete ===")


# ---------------------------------------------------------------------------
# Database Cleanup
# ---------------------------------------------------------------------------

async def cleanup_old_data() -> None:
    """Delete DailyBrief caches older than 3 days."""
    from sqlalchemy import delete
    logger.info("=== Starting old data cleanup ===")
    
    threshold_date = date.today() - timedelta(days=3)
    try:
        async with async_session() as session:
            await session.execute(
                delete(DailyBrief)
                .where(DailyBrief.cache_date < threshold_date)
            )
            await session.commit()
        logger.info("Cleaned up caches older than %s", threshold_date)
    except Exception as e:
        logger.error("Failed to clean up old data: %s", e)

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
        name="Generate AI news broadcast",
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
        name="Deliver AI news broadcast",
        replace_existing=True,
    )

    # 1:00 AM IST — Cleanup old caches
    scheduler.add_job(
        cleanup_old_data,
        CronTrigger(hour=1, minute=0, timezone=IST),
        id="cleanup_old_data",
        name="Cleanup old data",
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
