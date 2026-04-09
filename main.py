"""
FastAPI application — Webhook handler for the Khabar AI Telegram bot.

Prime-time national broadcast — no pincode, no local news.
Conversation state machine:
- /start or first message → AWAITING_NAME
- Name received → REGISTERED (instant — no pincode needed)
- REGISTERED: NEWS/KHABAR, STOP/BAND, HELP/MADAD
- UNSUBSCRIBED: any message → re-register (AWAITING_NAME)
"""

import logging
from contextlib import asynccontextmanager
from datetime import date

from fastapi import FastAPI, Request, Response
from sqlalchemy import select
from telegram import Bot, Update
from telegram.constants import ParseMode

from config import get_settings
from database import (
    async_session,
    init_db,
    close_db,
    User,
    UserStatus,
    CityCache,
)
from agent import run_news_pipeline
from scheduler import set_bot, start_scheduler, stop_scheduler

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(name)-20s | %(levelname)-7s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("khabar")

settings = get_settings()
bot = Bot(token=settings.TELEGRAM_TOKEN)

# In-memory lock to prevent duplicate pipeline runs
_pipeline_in_progress = False

# National broadcast cache key (single cache for everyone)
NATIONAL_CACHE_KEY = "NATIONAL"


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup/shutdown lifecycle."""
    # --- Startup ---
    logger.info("Initialising database...")
    await init_db()

    logger.info("Setting up Telegram webhook...")
    webhook_url = f"{settings.APP_URL}/webhook"
    await bot.set_webhook(url=webhook_url)
    logger.info("Webhook set to %s", webhook_url)

    set_bot(bot)
    start_scheduler()

    logger.info("🚀 Khabar AI Prime-Time is live!")

    yield

    # --- Shutdown ---
    stop_scheduler()
    await bot.delete_webhook()
    await close_db()
    logger.info("Khabar AI shut down gracefully.")


app = FastAPI(
    title="Khabar AI",
    description="Prime-time national news broadcast on Telegram — Superfast 30, roz subah 9 baje.",
    version="2.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Health endpoint
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    return {"status": "ok", "service": "khabar-ai", "mode": "prime-time-national"}


# ---------------------------------------------------------------------------
# Message handler — Simplified State Machine (no pincode)
# ---------------------------------------------------------------------------

async def handle_message(update: Update) -> None:
    """Route incoming Telegram messages through the conversation state machine."""
    global _pipeline_in_progress
    message = update.message
    if message is None:
        return

    chat_id = message.chat_id
    text = (message.text or "").strip()

    # Fetch or create user
    async with async_session() as session:
        user = await session.get(User, chat_id)
        if user is None:
            user = User(chat_id=chat_id, status=UserStatus.NEW)
            session.add(user)
            await session.commit()
            await session.refresh(user)

    # ===================================================================
    # STATE: NEW or /start — Welcome and ask for name
    # ===================================================================
    if text.lower() == "/start" or user.status == UserStatus.NEW:
        async with async_session() as session:
            user = await session.get(User, chat_id)
            user.status = UserStatus.AWAITING_NAME
            await session.commit()

        await bot.send_message(
            chat_id=chat_id,
            text=(
                "🎙️ *Namaskar! Main Khabar AI hoon!*\n\n"
                "Main roz subah aapke liye India ki Top 30 khabrein "
                "voice mein bhejta hoon — bilkul free!\n\n"
                "National, International, Sports — sab kuch ek hi broadcast mein!\n\n"
                "Shuru karte hain — aapka naam kya hai?"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # ===================================================================
    # STATE: UNSUBSCRIBED — Any message triggers re-registration
    # ===================================================================
    if user.status == UserStatus.UNSUBSCRIBED:
        async with async_session() as session:
            user = await session.get(User, chat_id)
            user.status = UserStatus.AWAITING_NAME
            await session.commit()

        await bot.send_message(
            chat_id=chat_id,
            text=(
                "🎙️ *Wapas aane ka shukriya!*\n\n"
                "Chaliye phir se shuru karte hain.\n"
                "Aapka naam kya hai?"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # ===================================================================
    # STATE: AWAITING_NAME — Save name, REGISTER immediately (no pincode)
    # ===================================================================
    if user.status == UserStatus.AWAITING_NAME:
        name = text[:100]

        async with async_session() as session:
            user = await session.get(User, chat_id)
            user.name = name
            user.status = UserStatus.REGISTERED
            await session.commit()

        await bot.send_message(
            chat_id=chat_id,
            text=(
                f"Namaskar *{name}*! 🎙️\n\n"
                "✅ Aap ab Khabar AI ke subscriber hain!\n\n"
                "Roz subah 9 baje aapko milega:\n"
                "📰 India ki Top National khabrein\n"
                "🌍 International aur Geopolitics\n"
                "⚽ Sports ki badi updates\n\n"
                "Abhi sunne ke liye *NEWS* type karein!"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # ===================================================================
    # STATE: AWAITING_PINCODE — Legacy: auto-register (pincode no longer needed)
    # ===================================================================
    if user.status == UserStatus.AWAITING_PINCODE:
        # Old users stuck in this state — just register them
        async with async_session() as session:
            user = await session.get(User, chat_id)
            user.status = UserStatus.REGISTERED
            await session.commit()

        await bot.send_message(
            chat_id=chat_id,
            text=(
                "🎙️ *Khabar AI ab National Prime-Time broadcast karta hai!*\n\n"
                "Aapko ab pincode ki zaroorat nahi — "
                "India ki Top 30 khabrein seedha aapke Telegram par.\n\n"
                "Abhi sunne ke liye *NEWS* type karein!"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # ===================================================================
    # REGISTERED USER — Command handling
    # ===================================================================

    text_lower = text.lower().strip("/")

    # --- NEWS / khabar --- Send today's national broadcast
    if text_lower in ("news", "khabar"):
        today = date.today()

        async with async_session() as session:
            cache_result = await session.execute(
                select(CityCache)
                .where(CityCache.city == NATIONAL_CACHE_KEY)
                .where(CityCache.cache_date == today)
            )
            cache = cache_result.scalar_one_or_none()

        # --- No cache? Generate national broadcast on-demand ---
        if cache is None:
            if _pipeline_in_progress:
                await bot.send_message(
                    chat_id=chat_id,
                    text="⏳ Broadcast already generate ho raha hai... bas thoda aur ruko! 🎙️",
                )
                return

            await bot.send_message(
                chat_id=chat_id,
                text="⏳ Aapka Prime-Time broadcast taiyaar ho raha hai... 30 seconds ruko! 🎙️",
            )
            _pipeline_in_progress = True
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
                logger.info("National broadcast cache created")
            except Exception as e:
                _pipeline_in_progress = False
                logger.error("On-demand broadcast failed: %s", e)
                await bot.send_message(
                    chat_id=chat_id,
                    text=(
                        "❌ Broadcast generate karne mein problem aayi.\n"
                        "Kripya thodi der baad dobara try karein."
                    ),
                )
                return
            finally:
                _pipeline_in_progress = False

        # --- Deliver from cache ---
        if cache.audio_path:
            try:
                with open(cache.audio_path, "rb") as audio:
                    await bot.send_voice(
                        chat_id=chat_id,
                        voice=audio,
                        caption="🎙️ Khabar Superfast — Aaj ki Top 30 khabrein!",
                    )
            except Exception as e:
                logger.error("Failed to send cached audio: %s", e)
                await bot.send_message(
                    chat_id=chat_id,
                    text=f"🎙️ *Khabar Superfast:*\n\n{cache.script}",
                    parse_mode=ParseMode.MARKDOWN,
                )
        elif cache.script:
            await bot.send_message(
                chat_id=chat_id,
                text=f"🎙️ *Khabar Superfast:*\n\n{cache.script}",
                parse_mode=ParseMode.MARKDOWN,
            )
        return

    # --- STOP / band --- Unsubscribe
    if text_lower in ("stop", "band"):
        async with async_session() as session:
            user = await session.get(User, chat_id)
            user.status = UserStatus.UNSUBSCRIBED
            await session.commit()

        await bot.send_message(
            chat_id=chat_id,
            text=(
                "👋 Aapne successfully unsubscribe kar liya hai.\n\n"
                "Hum aapko miss karenge! Kabhi bhi wapas aana ho toh "
                "bas koi bhi message bhej dijiye."
            ),
        )
        return

    # --- HELP / madad --- Show commands
    if text_lower in ("help", "madad"):
        await bot.send_message(
            chat_id=chat_id,
            text=(
                "🎙️ *Khabar AI — Commands:*\n\n"
                "📰 *NEWS* ya *KHABAR* — Aaj ki Top 30 khabrein sunein\n"
                "🛑 *STOP* ya *BAND* — Unsubscribe karein\n"
                "❓ *HELP* ya *MADAD* — Yeh menu dekhein\n\n"
                "⏰ Roz subah 9 baje Prime-Time broadcast aata hai!"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # --- Default --- Remind about broadcast
    await bot.send_message(
        chat_id=chat_id,
        text=(
            f"Namaskar {user.name}! 🙏\n\n"
            "Aapka Prime-Time broadcast har subah 9 baje aayega.\n"
            "Abhi sunne ke liye *NEWS* type karein.\n"
            "Help ke liye *MADAD* type karein."
        ),
        parse_mode=ParseMode.MARKDOWN,
    )


# ---------------------------------------------------------------------------
# Webhook endpoint
# ---------------------------------------------------------------------------

@app.post("/webhook")
async def telegram_webhook(request: Request) -> Response:
    """Receive Telegram updates via webhook."""
    try:
        data = await request.json()
        update = Update.de_json(data=data, bot=bot)
        await handle_message(update)
    except Exception as e:
        logger.error("Webhook error: %s", e, exc_info=True)

    # Always return 200 to Telegram (avoid retries)
    return Response(status_code=200)


# ---------------------------------------------------------------------------
# Admin endpoints (for testing / manual triggers)
# ---------------------------------------------------------------------------

@app.post("/admin/generate-caches")
async def admin_generate_caches():
    """Manually trigger national broadcast cache generation."""
    from scheduler import generate_national_cache
    await generate_national_cache()
    return {"status": "done"}


@app.post("/admin/deliver")
async def admin_deliver():
    """Manually trigger delivery to all users."""
    from scheduler import deliver_to_all_users
    await deliver_to_all_users()
    return {"status": "done"}
