import asyncio
import json
import logging
import re

from config import get_settings
from llm.prompts import TRENDING_PROMPT
from llm.providers import get_llm_provider

logger = logging.getLogger(__name__)
settings = get_settings()

provider = get_llm_provider()

def build_category_user_prompt(articles: list[dict], category_name: str) -> str:
    sections = [f"PRIME-TIME BROADCAST — {category_name} Section"]
    for i, a in enumerate(articles):
        line = f"{i+1}. HEADLINE: {a['title']}"
        if a.get("description"):
            line += f"\n   DETAILS: {a['description'][:300]}"
        sections.append(line)
    
    sections.append(
        "\nRewrite ALL of these into the requested JSON format. "
        "Return ONLY valid JSON."
    )
    return "\n".join(sections)

def try_parse_json(raw: str) -> dict | None:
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

async def process_category(articles: list[dict], category_name: str, emoji: str, system_prompt: str) -> dict:
    if not articles:
        return {"category_name": category_name, "category_emoji": emoji, "news_items": []}
        
    user_prompt = build_category_user_prompt(articles, category_name)
    
    max_retries = 2
    for attempt in range(max_retries):
        try:
            raw_output = await provider.generate(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=0.3,
                max_tokens=3000
            )
            data = try_parse_json(raw_output)
            if data:
                data["category_name"] = category_name
                data["category_emoji"] = emoji
                return data
                
        except asyncio.TimeoutError:
            logger.error(f"LLM timeout for {category_name}")
        except Exception as e:
            error_str = str(e)
            if "429" in error_str or "rate_limit" in error_str.lower():
                await asyncio.sleep((attempt + 1) * 5)
            else:
                logger.error(f"LLM API error for {category_name}: {e}")
                break
                
    return {"category_name": category_name, "category_emoji": emoji, "news_items": []}

async def process_trending(articles: list[dict]) -> list[str]:
    if not articles:
        return []
    
    titles = [a['title'] for a in articles]
    user_prompt = "Headlines:\n" + "\n".join(f"- {t}" for t in titles) + "\n\nExtract the top 5 trending topics."
    
    try:
        raw_output = await provider.generate(
            system_prompt=TRENDING_PROMPT,
            user_prompt=user_prompt,
            temperature=0.3,
            max_tokens=500
        )
        data = try_parse_json(raw_output)
        if data and "trending_topics" in data:
            return data["trending_topics"][:5]
    except asyncio.TimeoutError:
        logger.error("LLM timeout for trending topics")
    except Exception as e:
        logger.error(f"LLM API error for trending: {e}")
    return []
