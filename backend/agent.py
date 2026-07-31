"""
Prime-time national news pipeline for Khabar AI using Map-Reduce architecture.

Pipeline:
1. news_fetcher.py fetches ~30 real articles across 3 categories
2. Map-reduce Groq LLM calls produce JSON scripts individually for categorises
3. JSON is assembled into flowing Markdown text
4. Semantic deduplication applied to filter repeats
"""

import asyncio
import logging
from typing import Optional

from news_fetcher import fetch_all_news
from config import get_settings
from llm.rag import RAGSystem
from llm.summarizer import process_category, process_trending
from llm.deduper import assemble_broadcast
from llm.prompts import (
    AI_PROMPT,
    TECH_BIZ_PROMPT,
    TECH_POLICY_PROMPT
)

logger = logging.getLogger(__name__)
settings = get_settings()

async def _generate_script(categorized_articles: dict[str, list[dict]]) -> str:
    total_articles = sum(len(v) for v in categorized_articles.values())
    if total_articles == 0:
        return "📰 Morning Brief\n\nNo news available today."

    all_articles = []
    for cats in categorized_articles.values():
        all_articles.extend(cats)

    ai, tech_biz, tech_policy, trending_topics = await asyncio.gather(
        process_category(categorized_articles.get("ai", []), "AI Breakthroughs", "🤖", AI_PROMPT),
        process_category(categorized_articles.get("tech_biz", []), "Tech & Startups", "💼", TECH_BIZ_PROMPT),
        process_category(categorized_articles.get("tech_policy", []), "Global Tech Policy", "🌐", TECH_POLICY_PROMPT),
        process_trending(all_articles)
    )
    
    broadcast_json = {
        "trending": trending_topics,
        "categories": [ai, tech_biz, tech_policy],
    }
    
    word_count = sum(len(c.get("news_items", [])) for c in broadcast_json["categories"])
    logger.info(f"Assembled Map-Reduce JSON: {word_count}/{total_articles} items generated")
    
    script = assemble_broadcast(broadcast_json)
    return script

async def run_news_pipeline() -> str:
    """
    Run the news pipeline.
    Returns:
        str: markdown_script
    """
    logger.info("📰 Starting Text-First news pipeline MAP-REDUCE")

    categorized_articles = await fetch_all_news()

    total = sum(len(v) for v in categorized_articles.values())
    logger.info("Fetched %d total articles", total)

    script = await _generate_script(categorized_articles)

    # Ingest into RAG system
    logger.info("Ingesting articles into RAG system...")
    try:
        all_articles = []
        for cats in categorized_articles.values():
            all_articles.extend(cats)
        # Offload CPU bound embedding to thread
        rag = RAGSystem()
        await asyncio.to_thread(rag.ingest_articles, all_articles)
    except Exception as e:
        logger.error(f"Failed to ingest articles into RAG: {e}")

    logger.info(
        "Pipeline complete: %d articles, script=%d words",
        total, len(script.split()),
    )
    return script

