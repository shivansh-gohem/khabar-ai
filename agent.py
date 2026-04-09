"""
Prime-time national news pipeline for Khabar AI using Map-Reduce architecture.

Pipeline:
1. news_fetcher.py fetches ~30 real articles across 3 categories
2. Map-reduce Groq LLM calls produce JSON scripts individually for categorises
3. JSON is assembled into flowing TTS-ready plain text
4. Semantic deduplication applied to filter repeats
5. Edge TTS generates rapid-fire MP3 voice note (+15% speed)
"""

import asyncio
import json
import logging
import re
from typing import Optional

import groq

from news_fetcher import fetch_all_news, fetch_weather
from voice import generate_audio as tts_generate
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

_groq_client = groq.Groq(api_key=settings.GROQ_API_KEY)
GROQ_MODEL = "llama-3.3-70b-versatile"

# ---------------------------------------------------------------------------
# Map-Reduce Prompts
# ---------------------------------------------------------------------------

_COMMON_RULES = """
CRITICAL RULES:
USE MODERN HINGLISH: Speak like a modern Indian RJ. Use common English words mixed with Hindi.
BAD: 'Kerala mein vidhan sabha chunav ke liye matdan ho raha hai.'
GOOD: 'Aaj Kerala aur Assam mein assembly elections ke liye voting chal rahi hai.'

NEVER REPEAT YOURSELF: Write EXACTLY ONE highly detailed, punchy sentence per news story.
ZERO SOURCE ATTRIBUTION: Never mention news agencies.
THE PUNCTUATION DIRECTIVE: You must use strict, correct Hindi punctuation. Every single sentence MUST end with a clear period (.). Keep sentences short (under 15 words). Do NOT use long, run-on sentences.

BANNED WORDS (Do NOT use these as they break the audio engine):
"घट", "घटी", "दर्ज की गई", "सुनिश्चित", "संभावना", "प्राप्त", "निर्णय", "घोषणा".

USE THESE INSTEAD (TTS-Safe words):
"कम", "गिर", "रिकॉर्ड हुई", "पक्का", "चांस", "मिला", "फैसला", "अनाउंसमेंट".

Example: Instead of "कीमतें घट रही हैं" (Bad), ALWAYS use "कीमतें कम हो रही हैं" or "कीमतें गिर रही हैं" (Good).

OUTPUT FORMAT: You must output ONLY valid JSON.
"""

_NATIONAL_PROMPT = f"""You are the Lead Anchor for a modern Indian news podcast. Your job is to convert raw NATIONAL news articles into a JSON script.
{_COMMON_RULES}
RULE: If an article is NOT strictly about NATIONAL / DOMESTIC INDIAN NEWS, you MUST silently ignore it. Do not force off-topic news into this category.

Required JSON format:
{{
"category_intro": "A 1-sentence punchy Hinglish transition into today's national news",
"news_items": [
{{"text": "[One single, complete, natural Hinglish sentence with all facts.]"}}
]
}}
"""

_INTERNATIONAL_PROMPT = f"""You are the Lead Anchor for a modern Indian news podcast. Your job is to convert raw INTERNATIONAL / GEOPOLITICS news articles into a JSON script.
{_COMMON_RULES}
RULE: If an article is NOT strictly about INTERNATIONAL / WORLD NEWS / GEOPOLITICS, you MUST silently ignore it. Do not force local or off-topic news into this category.

Required JSON format:
{{
"category_intro": "A 1-sentence punchy Hinglish transition into today's international and global news",
"news_items": [
{{"text": "[One single, complete, natural Hinglish sentence with all facts.]"}}
]
}}
"""

_SPORTS_PROMPT = f"""You are the Lead Anchor for a modern Indian news podcast. Your job is to convert raw SPORTS news articles into a JSON script.
{_COMMON_RULES}
RULE: If an article is NOT strictly about SPORTS, you MUST silently ignore it. Do not force political or local news into this category.

Required JSON format:
{{
"category_intro": "A 1-sentence punchy Hinglish transition into today's sports news",
"news_items": [
{{"text": "[One single, complete, natural Hinglish sentence with all facts.]"}}
]
}}
"""

def _build_category_user_prompt(articles: list[dict], category_name: str) -> str:
    sections = [f"PRIME-TIME NATIONAL BROADCAST — {category_name} Section"]
    for i, a in enumerate(articles):
        line = f"{i+1}. HEADLINE: {a['title']}"
        if a.get("description"):
            line += f"\n   DETAILS: {a['description'][:300]}"
        sections.append(line)
    
    sections.append(
        "\nRewrite ALL of these into the JSON format. "
        "Each story = EXACTLY 1 COMPLETE Hinglish sentence. "
        "No cliffhangers. No source names. "
        "Return ONLY valid JSON."
    )
    return "\n".join(sections)

def _try_parse_json(raw: str) -> dict | None:
    cleaned = re.sub(r'^```(?:json)?\s*', '', raw.strip(), flags=re.MULTILINE)
    cleaned = re.sub(r'```\s*$', '', cleaned.strip(), flags=re.MULTILINE)
    cleaned = cleaned.strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    match = re.search(r'\{.*\}', cleaned, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    brace_count = cleaned.count('{') - cleaned.count('}')
    if brace_count > 0:
        try:
            return json.loads(cleaned + '}' * brace_count)
        except json.JSONDecodeError:
            pass
    return None

async def _process_category(articles: list[dict], category_name: str, system_prompt: str) -> dict:
    if not articles:
        return {"category_name": category_name, "category_intro": "", "news_items": []}
        
    user_prompt = _build_category_user_prompt(articles, category_name)
    
    max_retries = 2
    for attempt in range(max_retries):
        try:
            response = await asyncio.wait_for(
                asyncio.to_thread(
                    _groq_client.chat.completions.create,
                    model=GROQ_MODEL,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0.3,
                    max_tokens=3000,
                ),
                timeout=60,
            )
            raw_output = response.choices[0].message.content.strip()
            data = _try_parse_json(raw_output)
            if data:
                data["category_name"] = category_name
                return data
                
        except asyncio.TimeoutError:
            logger.error(f"Groq timeout for {category_name}")
        except Exception as e:
            error_str = str(e)
            if "429" in error_str or "rate_limit" in error_str.lower():
                await asyncio.sleep((attempt + 1) * 5)
            else:
                logger.error(f"Groq API error for {category_name}: {e}")
                break
                
    return {"category_name": category_name, "category_intro": "", "news_items": []}

def _assemble_broadcast(broadcast_json: dict) -> str:
    parts: list[str] = []
    seen_sentences = set()
    seen_core_words = set()

    intro = broadcast_json.get("broadcast_intro", "").strip()
    if intro:
        parts.append(intro)
        seen_sentences.add(intro)

    for cat in broadcast_json.get("categories", []):
        items = cat.get("news_items", [])
        if not items:
            continue
            
        cat_intro = cat.get("category_intro", "").strip()
        if cat_intro and cat_intro not in seen_sentences:
            parts.append(cat_intro)
            seen_sentences.add(cat_intro)

        for item in items:
            text = item.get("text", "").strip()
            sentences = [s.strip() + "." for s in text.split(".") if len(s.strip()) > 5]
            
            clean_text = []
            for s in sentences:
                if s in seen_sentences:
                    continue
                
                # Sementic keyword extraction via intersection dedup
                words = [w.lower() for w in s.split() if len(w) > 5]
                
                # If more than 2 significant words in this sentence were already used in a previous sentence, skip it!
                overlap = len([w for w in words if w in seen_core_words])
                if overlap > 2:
                    continue
                
                seen_core_words.update(words)
                clean_text.append(s)
                seen_sentences.add(s)
            
            if clean_text:
                parts.append(" ".join(clean_text))

    outro = broadcast_json.get("broadcast_outro", "").strip()
    if outro and outro not in seen_sentences:
        parts.append(outro)

    script = "\n\n".join(parts)
    script = re.sub(r'[*_#\[\]`]', '', script)
    return script.strip()

async def _generate_script(categorized_articles: dict[str, list[dict]], weather: str = "") -> str:
    total_articles = sum(len(v) for v in categorized_articles.values())
    if total_articles == 0:
        return "Namaste doston! Khabar Superfast mein aapka swagat hai. Aaj ki khabrein fetch nahi ho payi. Dhanyawad!"

    national, international, sports = await asyncio.gather(
        _process_category(categorized_articles.get("national", []), "National", _NATIONAL_PROMPT),
        _process_category(categorized_articles.get("international", []), "International", _INTERNATIONAL_PROMPT),
        _process_category(categorized_articles.get("sports", []), "Sports", _SPORTS_PROMPT)
    )
    
    weather_text = f" Delhi mein aaj mausam {weather} hai." if weather else ""
    broadcast_json = {
        "broadcast_intro": f"Namaste doston, Khabar Superfast 30 mein aapka swagat hai! Aaj ki taaza aur badi khabrein is prakar hain.{weather_text}",
        "categories": [national, international, sports],
        "broadcast_outro": "Ye thi aaj ki sabse badi khabrein. Khabar Superfast par judne ke liye dhanyawad, kal phir milenge!"
    }
    
    word_count = sum(len(c.get("news_items", [])) for c in broadcast_json["categories"])
    logger.info(f"Assembled Map-Reduce JSON: {word_count}/{total_articles} items generated")
    
    script = _assemble_broadcast(broadcast_json)
    return script

async def run_news_pipeline() -> tuple[str, Optional[str]]:
    logger.info("🎙️ Starting PRIME-TIME news pipeline MAP-REDUCE")

    categorized_articles, weather = await asyncio.gather(
        fetch_all_news(),
        fetch_weather("Delhi"),
    )

    total = sum(len(v) for v in categorized_articles.values())
    logger.info("Fetched %d total articles + weather='%s'", total, weather)

    script = await _generate_script(categorized_articles, weather=weather)

    audio_path: Optional[str] = None
    try:
        audio_path = await tts_generate(script, "national_broadcast")
    except RuntimeError as e:
        logger.error("Audio generation failed: %s", e)

    logger.info(
        "Pipeline complete: %d articles, script=%d words, audio=%s",
        total, len(script.split()), "yes" if audio_path else "no",
    )
    return script, audio_path
