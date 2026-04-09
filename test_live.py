"""End-to-end PRIME-TIME pipeline test — fetches ~30 articles, Groq JSON, rapid-fire TTS."""

import asyncio
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(name)-20s | %(levelname)-7s | %(message)s",
)

async def main():
    from agent import run_news_pipeline

    print(f"\n{'='*60}")
    print(f"  LIVE TEST: PRIME-TIME NATIONAL BROADCAST")
    print(f"{'='*60}\n")

    script, audio_path = await run_news_pipeline()

    print(f"\n{'='*60}")
    print(f"  RESULT")
    print(f"{'='*60}")
    print(f"  Words: {len(script.split())}")
    print(f"  Audio: {audio_path or 'NONE'}")
    print(f"{'='*60}\n")
    print("FULL SCRIPT:\n")
    print(script)

if __name__ == "__main__":
    asyncio.run(main())
