"""
Text-to-Speech generation using Microsoft Edge TTS (hi-IN-MadhurNeural).

Generates .mp3 files directly — no ffmpeg dependency needed.
Telegram's send_voice() handles MP3 fine in all clients.
"""

import asyncio
import os
import re
import hashlib
import logging

import edge_tts

from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


def _clean_text(text: str) -> str:
    """Remove markdown formatting and extra whitespace for cleaner TTS."""
    clean = re.sub(r'[*_#\[\]`]', '', text)
    clean = re.sub(r'\s+', ' ', clean).strip()
    return clean


async def generate_audio(script: str, city: str) -> str:
    """
    Generate an MP3 voice note from a Hinglish script using edge-tts.

    Args:
        script: The radio-style news script in Hinglish.
        city: City name used for naming the output file.

    Returns:
        Absolute path to the generated .mp3 file.

    Raises:
        RuntimeError: If TTS generation fails.
    """
    os.makedirs(settings.AUDIO_DIR, exist_ok=True)

    # Clean text for better TTS output
    clean_script = _clean_text(script)

    # Deterministic filename based on script content
    script_hash = hashlib.md5(clean_script.encode("utf-8")).hexdigest()[:12]
    safe_city = city.lower().replace(" ", "_")
    mp3_path = os.path.join(settings.AUDIO_DIR, f"khabar_{safe_city}_{script_hash}.mp3")

    # Skip regeneration if audio already exists
    if os.path.exists(mp3_path):
        logger.info("Audio already cached at %s", mp3_path)
        return mp3_path

    try:
        logger.info("Generating TTS for %s (%d chars)...", city, len(clean_script))

        communicate = edge_tts.Communicate(
            text=clean_script,
            voice=settings.TTS_VOICE,
            rate="-3%",       # Slightly slower for clarity
            volume="+15%",    # Louder for phone speakers
        )
        await communicate.save(mp3_path)

        file_size_kb = os.path.getsize(mp3_path) / 1024
        logger.info("Generated voice note: %s (%.1f KB)", mp3_path, file_size_kb)
        return mp3_path

    except Exception as e:
        logger.error("TTS generation failed for %s: %s", city, e)
        # Clean up partial file
        if os.path.exists(mp3_path):
            os.remove(mp3_path)
        raise RuntimeError(f"TTS generation failed: {e}") from e
