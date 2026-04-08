"""
FastAPI application — Webhook handler for the Khabar AI Telegram bot.

Conversation state machine:
- /start or first message → AWAITING_NAME
- Name received → AWAITING_PINCODE
- Valid 6-digit pincode → REGISTERED (pincode lookup for city/state)
- REGISTERED: NEWS/KHABAR, STOP/BAND, HELP/MADAD
- UNSUBSCRIBED: any message → re-register (AWAITING_NAME)
"""

import logging
from contextlib import asynccontextmanager
from datetime import date

import httpx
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

# In-memory lock to prevent duplicate pipeline runs for the same city
_pipeline_in_progress: set[str] = set()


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

    logger.info("🚀 Khabar AI is live!")

    yield

    # --- Shutdown ---
    stop_scheduler()
    await bot.delete_webhook()
    await close_db()
    logger.info("Khabar AI shut down gracefully.")


app = FastAPI(
    title="Khabar AI",
    description="Hyperlocal voice news agent for Telegram — Aapke gaon ki awaaz, roz subah 9 baje.",
    version="1.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Health endpoint
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    return {"status": "ok", "service": "khabar-ai"}


# ---------------------------------------------------------------------------
# Pincode lookup
# ---------------------------------------------------------------------------

async def lookup_pincode(pincode: str) -> dict | None:
    """
    Resolve a pincode to city (district) + state using api.postalpincode.in.

    Returns:
        {"city": "...", "state": "..."} or None on failure.
    """
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"https://api.postalpincode.in/pincode/{pincode}")
            resp.raise_for_status()
            data = resp.json()

        if data and data[0].get("Status") == "Success":
            po = data[0]["PostOffice"][0]
            return {
                "city": po.get("District", ""),
                "state": po.get("State", ""),
            }
    except Exception as e:
        logger.error("Pincode lookup failed for %s: %s", pincode, e)

    return None


# ---------------------------------------------------------------------------
# Message handler — State Machine
# ---------------------------------------------------------------------------

async def handle_message(update: Update) -> None:
    """Route incoming Telegram messages through the conversation state machine."""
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
                "🎙️ *Namaste! Main Khabar AI hoon!*\n\n"
                "Main roz subah 9 baje aapke ilaake ki "
                "Top 5 khabrein voice mein bhejta hoon — bilkul free!\n\n"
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
    # STATE: AWAITING_NAME — Save name, ask for pincode
    # ===================================================================
    if user.status == UserStatus.AWAITING_NAME:
        name = text[:100]

        async with async_session() as session:
            user = await session.get(User, chat_id)
            user.name = name
            user.status = UserStatus.AWAITING_PINCODE
            await session.commit()

        await bot.send_message(
            chat_id=chat_id,
            text=(
                f"Namaste *{name}*! 😊\n\n"
                "Aapka 6-digit pincode kya hai?\n"
                "_(Example: 480001)_"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # ===================================================================
    # STATE: AWAITING_PINCODE — Validate, lookup, register
    # ===================================================================
    if user.status == UserStatus.AWAITING_PINCODE:
        pincode = text.strip()

        # Validate format
        if not pincode.isdigit() or len(pincode) != 6:
            await bot.send_message(
                chat_id=chat_id,
                text="❌ Yeh valid pincode nahi lag raha. Kripya 6-digit pincode enter karein:\n_(Example: 480001)_",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        # Lookup city + state
        location = await lookup_pincode(pincode)
        if location is None:
            await bot.send_message(
                chat_id=chat_id,
                text="⚠️ Pincode lookup mein problem aayi. Kripya dobara try karein:",
            )
            return

        # Register the user
        async with async_session() as session:
            user = await session.get(User, chat_id)
            user.pincode = pincode
            user.city = location["city"]
            user.state = location["state"]
            user.status = UserStatus.REGISTERED
            await session.commit()

        await bot.send_message(
            chat_id=chat_id,
            text=(
                "✅ *Perfect!*\n\n"
                f"📍 Aapko *{location['city']}, {location['state']}* ki khabrein milenge.\n\n"
                "Kal subah 9 baje se voice news shuru ho jayegi! 🎙️\n\n"
                "Commands:\n"
                "📰 *NEWS* — abhi khabrein sunein\n"
                "🛑 *STOP* — unsubscribe"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # ===================================================================
    # REGISTERED USER — Command handling
    # ===================================================================

    text_lower = text.lower().strip("/")

    # --- NEWS / khabar --- Send today's news (cached or on-demand)
    if text_lower in ("news", "khabar"):
        today = date.today()

        async with async_session() as session:
            cache_result = await session.execute(
                select(CityCache)
                .where(CityCache.city == user.city)
                .where(CityCache.cache_date == today)
            )
            cache = cache_result.scalar_one_or_none()

        # --- No cache? Fetch on-demand ---
        if cache is None:
            # Prevent duplicate parallel pipelines for the same city
            if user.city in _pipeline_in_progress:
                await bot.send_message(
                    chat_id=chat_id,
                    text="⏳ Aapki khabrein already generate ho rahi hain... bas thoda aur ruko! 🎙️",
                )
                return

            await bot.send_message(
                chat_id=chat_id,
                text="⏳ Aapke liye khabrein fetch ho rahi hain... thoda ruko! 🎙️",
            )
            _pipeline_in_progress.add(user.city)
            try:
                script, audio_path = await run_news_pipeline(user.city, user.state)
                # Cache it so other users in the same city get it instantly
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
                logger.info("On-demand cache created for %s", user.city)
            except Exception as e:
                _pipeline_in_progress.discard(user.city)
                logger.error("On-demand news fetch failed for %s: %s", user.city, e)
                await bot.send_message(
                    chat_id=chat_id,
                    text=(
                        "❌ Khabrein fetch karne mein problem aayi.\n"
                        "Kripya thodi der baad dobara try karein."
                    ),
                )
                return
            finally:
                _pipeline_in_progress.discard(user.city)

        # --- Deliver from cache (existing or freshly generated) ---
        if cache.audio_path:
            try:
                with open(cache.audio_path, "rb") as audio:
                    await bot.send_voice(
                        chat_id=chat_id,
                        voice=audio,
                        caption=f"🎙️ {user.city} ki aaj ki taaza khabrein!",
                    )
            except Exception as e:
                logger.error("Failed to send cached audio: %s", e)
                await bot.send_message(
                    chat_id=chat_id,
                    text=f"🎙️ *{user.city} ki khabrein:*\n\n{cache.script}",
                    parse_mode=ParseMode.MARKDOWN,
                )
        elif cache.script:
            await bot.send_message(
                chat_id=chat_id,
                text=f"🎙️ *{user.city} ki khabrein:*\n\n{cache.script}",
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
                "📰 *NEWS* ya *KHABAR* — Aaj ki khabrein abhi sunein\n"
                "🛑 *STOP* ya *BAND* — Unsubscribe karein\n"
                "❓ *HELP* ya *MADAD* — Yeh menu dekhein\n\n"
                f"📍 Aapka sheher: *{user.city}*\n"
                "⏰ Roz subah 9 baje voice news aati hai!"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # --- Default --- Remind about 9am delivery
    await bot.send_message(
        chat_id=chat_id,
        text=(
            f"Namaste {user.name}! 🙏\n\n"
            f"Aapki {user.city} ki khabrein har subah 9 baje aayengi.\n"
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
    """Manually trigger cache generation for all cities."""
    from scheduler import generate_city_caches
    await generate_city_caches()
    return {"status": "done"}


@app.post("/admin/deliver")
async def admin_deliver():
    """Manually trigger delivery to all users."""
    from scheduler import deliver_to_all_users
    await deliver_to_all_users()
    return {"status": "done"}
