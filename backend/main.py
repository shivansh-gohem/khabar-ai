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

from fastapi import FastAPI, Request, Response, Depends, HTTPException, Security
from fastapi.security import APIKeyHeader
from sqlalchemy import select
from telegram import Bot, Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.constants import ParseMode

from config import get_settings
from database import (
    async_session,
    init_db,
    close_db,
    User,
    UserStatus,
    DailyBrief,
)
from agent import run_news_pipeline
from scheduler import set_bot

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

    logger.info("🚀 Khabar AI Prime-Time is live!")

    yield

    # --- Shutdown ---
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

async def send_settings_menu(chat_id: int, user: User, edit_message_id: int = None) -> None:
    interests = user.interests.split(",") if user.interests else []

    keyboard = [
        [
            InlineKeyboardButton(f"AI Breakthroughs {'✅' if 'ai' in interests else ''}", callback_data="int_ai"),
            InlineKeyboardButton(f"Tech Biz {'✅' if 'tech_biz' in interests else ''}", callback_data="int_tech_biz"),
        ],
        [
            InlineKeyboardButton(f"Tech Policy {'✅' if 'tech_policy' in interests else ''}", callback_data="int_tech_policy"),
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    text = "⚙️ *Settings*\n\nTap to toggle your preferences:"

    if edit_message_id:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=edit_message_id,
            text=text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=reply_markup
        )
    else:
        await bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=reply_markup
        )

async def handle_callback(query) -> None:
    chat_id = query.message.chat_id
    data = query.data

    async with async_session() as session:
        user = await session.get(User, chat_id)
        if not user:
            await query.answer("User not found.")
            return

        if data.startswith("int_"):
            interest = data.split("_")[1]
            current = user.interests.split(",") if user.interests else []
            if interest in current:
                current.remove(interest)
            else:
                current.append(interest)
            
            # Don't let them remove all interests
            if not current:
                await query.answer("You must select at least one interest!")
                return

            user.interests = ",".join(current)
            await session.commit()
            await query.answer(f"Toggled {interest}")
            await send_settings_menu(chat_id, user, query.message.message_id)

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
                "📰 *Namaskar! Main Khabar AI hoon!*\n\n"
                "Main roz subah aapke liye Top AI aur Tech khabrein "
                "text format mein bhejta hoon — bilkul free!\n\n"
                "AI Breakthroughs, Startups, Tech Policy — sab kuch ek hi jagah!\n\n"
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
                f"Namaskar *{name}*! 📰\n\n"
                "✅ Aap ab Khabar AI ke subscriber hain!\n\n"
                "Roz subah 9 baje aapko milega:\n"
                "🤖 AI Breakthroughs\n"
                "💼 Tech & Startups\n"
                "🌐 Global Tech Policy\n\n"
                "Abhi padhne ke liye *NEWS* type karein!"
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
                "📰 *Khabar AI ab AI-First ho gaya hai!*\n\n"
                "Aapko ab pincode ki zaroorat nahi — "
                "AI aur Tech ki Top khabrein seedha aapke Telegram par.\n\n"
                "Abhi padhne ke liye *NEWS* type karein!"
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
                select(DailyBrief)
                .where(DailyBrief.broadcast_type == NATIONAL_CACHE_KEY)
                .where(DailyBrief.cache_date == today)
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
                text="⏳ Aapka Morning Brief taiyaar ho raha hai... 30 seconds ruko! 📰",
            )
            _pipeline_in_progress = True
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
        if cache.script:
            # Telegram's limit is 4096. Chunk by double-newlines to avoid breaking Markdown.
            paragraphs = cache.script.split("\n\n")
            chunk = ""
            for p in paragraphs:
                if len(chunk) + len(p) + 2 > 4000:
                    await bot.send_message(chat_id=chat_id, text=chunk.strip(), parse_mode=ParseMode.MARKDOWN)
                    chunk = p + "\n\n"
                else:
                    chunk += p + "\n\n"
            if chunk.strip():
                try:
                    await bot.send_message(chat_id=chat_id, text=chunk.strip(), parse_mode=ParseMode.MARKDOWN)
                except Exception as e:
                    logger.error(f"Failed to send final chunk: {e}")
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

    # --- SETTINGS / settings --- Delivery preferences
    if text_lower in ("settings", "/settings"):
        async with async_session() as session:
            user = await session.get(User, chat_id)
        await send_settings_menu(chat_id, user)
        return

    # --- HELP / madad --- Show commands
    if text_lower in ("help", "madad"):
        await bot.send_message(
            chat_id=chat_id,
            text=(
                "📰 *Khabar AI — Commands:*\n\n"
                "📰 *NEWS* ya *KHABAR* — Aaj ki taaza khabrein padhein\n"
                "⚙️ */settings* — Delivery preferences change karein\n"
                "🛑 *STOP* ya *BAND* — Unsubscribe karein\n"
                "❓ *HELP* ya *MADAD* — Yeh menu dekhein\n\n"
                "⏰ Roz subah 9 baje Morning Brief aata hai!"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # --- Default --- Remind about broadcast
    await bot.send_message(
        chat_id=chat_id,
        text=(
            f"Namaskar {user.name}! 🙏\n\n"
            "Aapka Morning Brief har subah 9 baje aayega.\n"
            "Abhi padhne ke liye *NEWS* type karein.\n"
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
        if update.callback_query:
            await handle_callback(update.callback_query)
        elif update.message:
            await handle_message(update)
    except Exception as e:
        logger.error("Webhook error: %s", e, exc_info=True)

    # Always return 200 to Telegram (avoid retries)
    return Response(status_code=200)


# ---------------------------------------------------------------------------
# Admin endpoints (for testing / manual triggers)
# ---------------------------------------------------------------------------

api_key_header = APIKeyHeader(name="X-API-Key")

def verify_api_key(api_key: str = Security(api_key_header)):
    if api_key != settings.ADMIN_API_KEY:
        raise HTTPException(status_code=403, detail="Invalid API Key")
    return api_key

@app.post("/admin/generate-caches", dependencies=[Depends(verify_api_key)])
async def admin_generate_caches():
    """Manually trigger national broadcast cache generation."""
    from scheduler import generate_national_cache
    await generate_national_cache()
    return {"status": "done"}


@app.post("/admin/deliver", dependencies=[Depends(verify_api_key)])
async def admin_deliver():
    """Manually trigger delivery to all users."""
    from scheduler import deliver_to_all_users
    await deliver_to_all_users()
    return {"status": "done"}
