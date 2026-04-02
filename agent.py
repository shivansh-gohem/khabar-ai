"""
News pipeline for Khabar AI — Direct fetch + single LLM call.

Pipeline:
1. news_fetcher.py fetches real articles (proper headers, city aliases, fallback)
2. Single Grok/xAI call writes the script from ACTUAL articles
3. No agent loop = no hallucination possible
4. edge-tts generates MP3 voice note (no ffmpeg needed)

The script ONLY uses articles that were actually fetched.
If zero articles are found, it says so honestly.
"""

import asyncio
import logging
from typing import Optional

from openai import OpenAI

from news_fetcher import fetch_news_for_city, fetch_weather
from voice import generate_audio as tts_generate
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

# Initialize Grok/xAI client (OpenAI-compatible API)
client = OpenAI(
    api_key=settings.GROK_API_KEY,
    base_url="https://api.x.ai/v1",
)


# ---------------------------------------------------------------------------
# Script generator — single Grok call with actual articles
# ---------------------------------------------------------------------------

async def _generate_script(articles: list[dict], city: str, state: str, weather: str = "") -> str:
    """
    Generate a Hinglish radio script from REAL fetched articles.

    Uses xAI Grok API (OpenAI-compatible). Articles are passed directly
    into the prompt so the LLM can ONLY use what was actually fetched.
    """
    if not articles:
        return (
            f"Namaste! Aaj {city} ki khabrein fetch nahi ho payi. "
            "Thodi der baad dobara NEWS type karein. "
            "Apna dhyan rakhein!"
        )

    # Format articles — strip any remaining publisher names from titles
    headlines = "\n".join(
        f"{i+1}. {a['title']}"
        + (f" — {a['description'][:200]}" if a.get('description') else "")
        for i, a in enumerate(articles)
    )

    system_prompt = f"""You are Khabar, a friendly and warm local Indian radio jockey delivering the morning news bulletin for {city}.

YOUR STYLE:
- You speak like a trusted neighborhood radio host — warm, conversational, natural.
- You present news as YOUR OWN observations, not as quotes from newspapers.
- You weave stories into continuous, flowing paragraphs like a real FM radio show.

STRICT RULES:
1. You MUST cover ALL {len(articles)} news stories provided. Do NOT skip even one.
2. Give each story about 30-40 words of coverage with the key facts.
3. NEVER say "Khabar number 1" or "Pehli khabar" or any numbered list. Just flow naturally.
4. NEVER mention ANY newspaper, publisher, website, or source name. No Bhaskar, Navbharat, Patrika, NDTV — nothing. Present as your own.
5. NEVER make up news or add stories not in the provided articles.
6. Start with: "Namaste {city} waalo! Main hoon Khabar, aur ye hain aaj ki taaza khabrein aapke sheher se..."
7. End with: "Toh ye thi aaj ki badi khabrein {city} se. Apna khayal rakhein, kal phir milenge!"
8. Use natural transitions: "Aur suniye...", "Ek aur baat...", "Wahi dusri taraf...", "Ab baat karte hain..."
9. Show empathy for sad news. Give practical advice for weather news.
10. Total length: 250-350 words. Plain text only — NO markdown, NO asterisks, NO hashtags."""

    weather_line = f"\nToday's weather in {city}: {weather}" if weather else ""

    user_prompt = (
        f"City: {city}, State: {state}\n"
        f"{weather_line}\n\n"
        f"Today's {len(articles)} news stories:\n\n"
        f"{headlines}\n\n"
        f"Write a 2-minute Hinglish radio news bulletin covering ALL {len(articles)} stories. "
        f"Weave them into natural flowing paragraphs. Do NOT skip any story. Do NOT use numbered lists."
        + (f" Also mention today's weather naturally at the end." if weather else "")
    )

    try:
        # Run with 60-second timeout
        response = await asyncio.wait_for(
            asyncio.to_thread(
                client.chat.completions.create,
                model="grok-3-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=2048,
                temperature=0.7,
            ),
            timeout=60,
        )

        script = response.choices[0].message.content.strip()
        word_count = len(script.split())
        logger.info(
            "Generated script for %s: %d words from %d articles",
            city, word_count, len(articles),
        )
        return script

    except asyncio.TimeoutError:
        logger.error("Grok timed out (60s) for %s — using fallback", city)
    except Exception as e:
        logger.error("Grok script generation failed for %s: %s", city, e, exc_info=True)

    # Manual fallback — clean titles, natural flow (no "Khabar number")
    fallback_lines = [f"Namaste {city} waalo! Aaj ki taaza khabrein aapke sheher se."]
    for a in articles:
        # Strip any remaining "- Source" from title
        title = a["title"].split(" - ")[0].strip()
        title = title.split(" | ")[0].strip()
        fallback_lines.append(title + ".")
    if weather:
        fallback_lines.append(f"Aur aaj mausam ka haal: {weather}.")
    fallback_lines.append(f"Ye thi aaj ki khabrein {city} se. Apna khayal rakhein!")
    return " ".join(fallback_lines)


# ---------------------------------------------------------------------------
# Main pipeline — called by scheduler and on-demand from main.py
# ---------------------------------------------------------------------------

async def run_news_pipeline(city: str, state: str) -> tuple[str, Optional[str]]:
    """
    Execute the full news pipeline for a city:

    1. Fetch real articles + weather (parallel)
    2. Generate Hinglish script from articles + weather (single Grok call)
    3. Generate voice note via edge-tts

    Returns:
        (script, audio_path) — audio_path is None if TTS fails.
    """
    logger.info("🎙️ Starting news pipeline for %s, %s", city, state)

    # Step 1: Fetch articles + weather in parallel
    articles, weather = await asyncio.gather(
        fetch_news_for_city(city, state),
        fetch_weather(city),
    )
    logger.info("Fetched %d articles + weather='%s' for %s", len(articles), weather, city)

    # Step 2: Generate script from real articles + weather
    script = await _generate_script(articles, city, state, weather=weather)

    if not script:
        script = (
            f"Namaste! Aaj {city} ki khabrein fetch nahi ho payi. "
            "Thodi der baad dobara NEWS type karein. "
            "Apna dhyan rakhein!"
        )

    # Step 3: Generate audio
    audio_path: Optional[str] = None
    try:
        audio_path = await tts_generate(script, city)
    except RuntimeError as e:
        logger.error("Audio generation failed for %s: %s", city, e)

    logger.info(
        "Pipeline complete for %s: %d articles, script=%d words, audio=%s",
        city, len(articles), len(script.split()),
        "yes" if audio_path else "no",
    )
    return script, audio_path

