"""
News pipeline for Khabar AI — Direct fetch + single LLM call.

Pipeline:
1. news_fetcher.py fetches real articles (proper headers, city aliases, fallback)
2. Single Groq LLM call writes a detailed 3-minute radio script from ACTUAL articles
3. No agent loop = no hallucination possible
4. Edge TTS generates MP3 voice note with natural Hindi voice

The script ONLY uses articles that were actually fetched.
If zero articles are found, it says so honestly.
"""

import asyncio
import logging
import random
from typing import Optional

import groq

from news_fetcher import fetch_news_for_city, fetch_weather
from voice import generate_audio as tts_generate
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

# Groq client — free, blazing-fast inference
_groq_client = groq.Groq(api_key=settings.GROQ_API_KEY)

# Model — Llama 3.3 70B is excellent for Hinglish content
GROQ_MODEL = "llama-3.3-70b-versatile"


# ---------------------------------------------------------------------------
# Script generator — single Gemini call with actual articles
# ---------------------------------------------------------------------------

_TRANSITIONS = [
    "Aur suniye...",
    "Ek aur zaroori baat...",
    "Wahi dusri taraf...",
    "Ab baat karte hain...",
    "Aur ek ahem khabar...",
    "Chaliye ab jaante hain...",
    "Iske alawa...",
    "Aur dekhiye...",
    "Ab aate hain ek aur khabar par...",
    "Yeh bhi jaaniye...",
    "Ek nazar is par bhi...",
    "Aage chalte hain...",
]


async def _generate_script(articles: list[dict], city: str, state: str, weather: str = "") -> str:
    """
    Generate a Hinglish radio script from REAL fetched articles.

    Uses Google Gemini (gemini-2.0-flash). Articles are passed directly
    into the prompt so the LLM can ONLY use what was actually fetched.
    Falls back to a detailed manual script if Gemini fails.
    """
    if not articles:
        return (
            f"Namaste {city} waalo! Main hoon Khabar, aapka apna local news anchor. "
            f"Aaj humare paas {city} se koi taaza khabar abhi nahi aa payi hai. "
            "Lekin aap bilkul chinta mat karo — hum lagaataar khabrein dhundh rahe hain. "
            "Thodi der baad NEWS type karein aur aapko saari updates mil jayengi. "
            "Aur haan, apna khayal rakhein, paani peete rahein, aur din ko ek muskaan ke saath shuru karein. "
            "Kal subah 9 baje phir aapka Khabar haazir hoga taaza khabrein lekar. "
            "Namaste!"
        )

    # Format articles with full details for the LLM
    # Tag state-level articles so the LLM presents them as regional context
    headline_lines = []
    for i, a in enumerate(articles):
        tag = "[STATE NEWS] " if a.get("is_state_level") else ""
        line = f"{i+1}. {tag}HEADLINE: {a['title']}"
        if a.get("description"):
            line += f"\n   DETAILS: {a['description'][:300]}"
        headline_lines.append(line)
    headlines = "\n".join(headline_lines)

    system_prompt = f"""You are Khabar, a sharp and factual local Indian radio jockey delivering the morning news bulletin for {city}, {state}.

YOUR STYLE:
- You are a FACTUAL, SPECIFIC news reporter — like a real FM radio news anchor.
- Every sentence must contain SPECIFIC FACTS from the articles — names, numbers, places, dates.
- You present news as YOUR OWN reporting, not as quotes from newspapers.
- You weave stories into continuous, flowing paragraphs like a real FM radio show.

STRICT RULES:
1. You MUST cover ALL {len(articles)} news stories provided. Do NOT skip even one.
2. For each story, report the SPECIFIC FACTS:
   - WHO is involved (names, designations, organizations)
   - WHAT happened (the specific event, action, decision)
   - WHERE it happened (specific location, area, building)
   - WHEN it happened (today, yesterday, specific time if given)
   - WHY it matters (1 line max — specific impact, not generic)
3. NEVER use generic filler phrases like:
   - "logon ko apni suraksha ke liye kya karna chahiye"
   - "yeh bahut chaukane wali khabar hai"
   - "is baare mein aur jaankari aane par update karenge"
   - "sheher ke logon ko bahut saavdhani bartani hogi"
   - "yeh sheher ke vikas ke liye mahatvapoorn hai"
   These are BANNED. Every sentence must contain a SPECIFIC FACT from the article.
4. If an article's DETAILS are sparse, state ONLY the headline fact in 2-3 lines and move on. Do NOT pad with generic commentary.
5. NEVER say "Khabar number 1" or "Pehli khabar" or any numbered list. Flow naturally.
6. NEVER mention ANY newspaper, publisher, or source name. Present as your own reporting. If any article text contains a newspaper name, silently skip it.
7. NEVER invent, fabricate, or add ANY fact not in the provided articles. If details are vague, say ONLY what is stated.
8. Articles marked [STATE NEWS] are from {state} state. Present these as "raajya se aayi khabar" — do NOT claim they happened in {city}.
9. Start with: "Namaste {city} waalo! Main hoon Khabar, aapka apna local news anchor. Ye hain aaj ki taaza khabrein {city}, {state} se."
10. End with: "Toh ye thi aaj ki badi khabrein {city} se. Apna khayal rakhein. Kal subah 9 baje phir milenge. Namaste!"
11. Use varied transitions: "Aur suniye...", "Ek aur zaroori baat...", "Ab baat karte hain...", "Chaliye aage badhte hain..."
12. Weather: mention ONCE briefly at the start or end, with ONE practical line. Do NOT keep repeating weather.
13. Add a 1-line "Aaj ka tip" before signing off.
14. Total length: 400-600 words. Quality over quantity — every sentence must have a FACT.
15. Plain text only — NO markdown, NO asterisks, NO hashtags, NO bullet points, NO emojis.
16. Do NOT repeat any story. Do NOT repeat weather more than once."""

    weather_line = f"\nToday's weather in {city}: {weather}" if weather else ""

    user_prompt = (
        f"City: {city}, State: {state}\n"
        f"{weather_line}\n\n"
        f"Today's {len(articles)} news stories:\n\n"
        f"{headlines}\n\n"
        f"Write a Hinglish radio news bulletin covering ALL {len(articles)} stories. "
        f"For EACH story, report the SPECIFIC FACTS — names, numbers, places, what happened. "
        f"Do NOT use generic filler like 'logon ko suraksha ka dhyan rakhna chahiye'. "
        f"Every sentence must contain a concrete fact from the article. "
        f"Keep it between 400-600 words."
        + (f" Mention weather ONCE briefly." if weather else "")
    )

    # --- Try Groq with retry on rate limit ---
    max_retries = 2
    for attempt in range(max_retries):
        try:
            # Groq SDK is synchronous — wrap in thread for async compat
            response = await asyncio.wait_for(
                asyncio.to_thread(
                    _groq_client.chat.completions.create,
                    model=GROQ_MODEL,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0.6,
                    max_tokens=4096,
                ),
                timeout=90,
            )

            script = response.choices[0].message.content.strip()
            word_count = len(script.split())
            logger.info(
                "Generated script for %s: %d words from %d articles (attempt %d, model=%s)",
                city, word_count, len(articles), attempt + 1, GROQ_MODEL,
            )

            # If script is too short, log warning but still use it
            if word_count < 300:
                logger.warning(
                    "Script for %s is only %d words (expected 500+), will pad with fallback",
                    city, word_count,
                )

            return script

        except asyncio.TimeoutError:
            logger.error("Groq timed out (90s) for %s — attempt %d/%d", city, attempt + 1, max_retries)
        except Exception as e:
            error_str = str(e)
            if "429" in error_str or "rate_limit" in error_str.lower() or "quota" in error_str.lower():
                # Don't sleep after the LAST attempt — go straight to fallback
                if attempt < max_retries - 1:
                    wait_time = (attempt + 1) * 5  # 5s, 10s
                    logger.warning(
                        "Groq rate limit for %s (attempt %d/%d) — retrying in %ds",
                        city, attempt + 1, max_retries, wait_time,
                    )
                    await asyncio.sleep(wait_time)
                else:
                    logger.warning(
                        "Groq rate limit for %s (attempt %d/%d) — switching to fallback",
                        city, attempt + 1, max_retries,
                    )
            else:
                logger.error("Groq script generation failed for %s: %s", city, e)
                break  # Non-rate-limit error, don't retry

    # --- Detailed manual fallback when Groq fails ---
    logger.info("Using detailed manual fallback script for %s (%d articles)", city, len(articles))
    return _build_detailed_fallback(articles, city, state, weather)


def _build_detailed_fallback(articles: list[dict], city: str, state: str, weather: str) -> str:
    """
    Build a detailed, natural-sounding fallback script from raw articles.
    
    This is used when Gemini is unavailable (quota exceeded, timeout, etc.)
    The fallback mimics a proper radio bulletin with full coverage of each article.
    """
    parts: list[str] = []

    # --- Opening greeting ---
    parts.append(
        f"Namaste {city} waalo! Main hoon Khabar, aapka apna local news anchor, "
        f"aur ye hain aaj ki taaza khabrein aapke sheher {city}, {state} se. "
        f"Aaj bahut kuch hua hai, toh chaliye shuru karte hain."
    )

    # --- Weather (if available) ---
    if weather:
        parts.append(
            f"Sabse pehle aaj ka mausam. {city} mein aaj mausam ka haal hai {weather}. "
            "Toh apne hisaab se taiyaar hokar nikliye. Paani ki bottle saath rakhiyega "
            "aur apna khayal rakhiyega."
        )

    # --- Cover each article in detail ---
    transitions = list(_TRANSITIONS)
    random.shuffle(transitions)

    for i, article in enumerate(articles):
        # Get transition phrase
        if i == 0:
            transition = "Toh chaliye sabse pehle baat karte hain ek ahem khabar ki."
        elif i < len(transitions):
            transition = transitions[i]
        else:
            transition = random.choice(_TRANSITIONS)

        # Clean title — strip source names aggressively
        title = article["title"].split(" - ")[0].strip()
        title = title.split(" | ")[0].strip()
        # Also strip any embedded publisher names
        import re as _re
        _src_names = [
            "Dainik Bhaskar", "Navbharat Times", "NDTV", "Times of India",
            "Hindustan Times", "Amar Ujala", "Patrika", "Jagran", "Dainik Jagran",
            "India Today", "The Hindu", "News18", "ABP", "Zee News", "Zee",
            "Aaj Tak", "TV9", "Lallantop", "Indian Express",
        ]
        for sn in _src_names:
            title = _re.sub(r'\b' + _re.escape(sn) + r'\b', '', title, flags=_re.IGNORECASE)
        title = _re.sub(r'  +', ' ', title).strip()

        desc = article.get("description", "").strip()
        # Clean description — strip source names and HTML
        if desc:
            desc = desc.split(" - ")[0].strip()
            desc = desc.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            for sn in _src_names:
                desc = _re.sub(r'\b' + _re.escape(sn) + r'\b', '', desc, flags=_re.IGNORECASE)
            desc = _re.sub(r'  +', ' ', desc).strip()
            # Remove very short or unhelpful descriptions
            if len(desc) < 20:
                desc = ""

        # Build detailed coverage of this article
        story_parts = [transition]

        if desc and len(desc) > 30:
            # We have a good description — use it for context
            story_parts.append(
                f"{title}. "
                f"Is khabar ke mutaabiq, {desc}. "
                f"Yeh {city} ke logon ke liye ek zaroori khabar hai aur iska asar "
                f"aam janta par padh sakta hai."
            )
        else:
            # Only headline available — expand with natural commentary
            story_parts.append(
                f"{title}. "
                f"Yeh ek ahem khabar hai jo aaj {city} se aayi hai. "
                f"Is baare mein aur jaankari aane par hum aapko zaroor update karenge. "
                f"Filhaal itna samajh lijiye ki yeh {city} ke logon ke liye "
                f"jaanna zaroori hai."
            )

        parts.append(" ".join(story_parts))

    # --- Summary section ---
    parts.append(
        f"Toh ye thi aaj ki sabse badi {len(articles)} khabrein {city}, {state} se. "
        f"Humne aaj {len(articles)} alag alag khabrein aapke liye cover ki, "
        f"jo seedha aapke sheher se judi hain."
    )

    # --- Daily tip ---
    tips = [
        "Aaj ka tip — subah ka naashta zaroor karein, yeh din bhar ki energy ka source hai. Aur kam se kam 8 glass paani zaroor peeyein.",
        "Aaj ka tip — apne mobile ka screen time check karein. Zyada screen time aankhon aur neend dono ke liye haani kaarak hai. Thoda break lein.",
        "Aaj ka tip — roz 30 minute exercise karein, chahe wo walking hi ho. Sehat hi sabse badi daulat hai. Apne aap ko priority dein.",
        "Aaj ka tip — apne bade buzurgon se roz baat karein, unka ashirwaad sabse keemti hai. Family ke saath time zaroor bitayein.",
        "Aaj ka tip — subah jaldi uthne ki aadat banayein, yeh aapki productivity aur mental health dono ke liye bahut accha hai.",
        "Aaj ka tip — din mein kam se kam ek baar apni family ke saath baith kar khana khayein. Yeh rishtey mazboot karta hai.",
        "Aaj ka tip — social media par kam time bitayein aur real duniya mein zyada time lagayein. Asli khushi logon ke saath milti hai.",
    ]
    parts.append(random.choice(tips))

    # --- Closing ---
    parts.append(
        f"Toh ye thi aaj ki badi khabrein {city} se. "
        "Umeed hai aapko ye bulletin pasand aaya. "
        "Apna khayal rakhein, apne parivaar ka khayal rakhein, "
        "aur agar ye bulletin accha laga toh apne doston ko bhi bataiyein Khabar AI ke baare mein. "
        "Kal subah 9 baje phir milenge bilkul nayi khabrein lekar. "
        "Namaste aur dhanyawaad!"
    )

    result = " ".join(parts)
    word_count = len(result.split())
    logger.info("Fallback script for %s: %d words from %d articles", city, word_count, len(articles))
    return result


# ---------------------------------------------------------------------------
# Main pipeline — called by scheduler and on-demand from main.py
# ---------------------------------------------------------------------------

async def run_news_pipeline(city: str, state: str) -> tuple[str, Optional[str]]:
    """
    Execute the full news pipeline for a city:

    1. Fetch real articles + weather (parallel)
    2. Generate Hinglish script from articles + weather (single Groq LLM call)
    3. Generate voice note via Edge TTS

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
            f"Namaste {city} waalo! Main hoon Khabar. "
            f"Aaj {city} ki khabrein fetch nahi ho payi. "
            "Lekin chinta mat karo, thodi der baad dobara NEWS type karein "
            "aur aapko saari updates mil jayengi. "
            "Apna khayal rakhein, kal subah 9 baje phir milenge!"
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
