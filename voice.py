"""
Text-to-Speech generation using Microsoft Edge TTS (hi-IN-SwaraNeural).

Generates .mp3 files with natural-sounding Indian Hindi voice.
Edge TTS supports SSML-like prosody, proper pauses, and inflection —
far superior to gTTS for radio-style bulletins.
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

# Warm, clear female Hindi voice — best for news bulletins
VOICE = "hi-IN-SwaraNeural"
# Slightly faster rate so the bulletin doesn't drag
RATE = "+8%"
# Slightly higher volume for clarity
VOLUME = "+10%"


def _clean_text(text: str) -> str:
    """
    Clean text for better TTS output.

    - Strips markdown formatting
    - Normalises whitespace
    - Inserts natural pauses at paragraph boundaries
    """
    # Remove markdown formatting
    clean = re.sub(r'[*_#\[\]`]', '', text)
    # Collapse multiple spaces
    clean = re.sub(r'[ \t]+', ' ', clean)
    # Replace paragraph breaks with a pause marker (comma + space)
    # Edge TTS naturally pauses at periods and commas
    clean = re.sub(r'\n{2,}', '. ', clean)
    clean = re.sub(r'\n', ' ', clean)
    clean = clean.strip()
    return clean


async def _generate_edge_tts(clean_script: str, mp3_path: str) -> None:
    """Generate MP3 using edge-tts with natural Hindi voice."""
    communicate = edge_tts.Communicate(
        text=clean_script,
        voice=VOICE,
        rate=RATE,
        volume=VOLUME,
    )
    await communicate.save(mp3_path)


async def generate_audio(script: str, city: str) -> str:
    """
    Generate an MP3 voice note from a Hinglish script using Edge TTS.

    Uses hi-IN-SwaraNeural — a warm, clear female Hindi voice with
    natural inflection and proper pauses. Much clearer than gTTS.

    Args:
        script: The radio-style news script in Hinglish.
        city: City name used for naming the output file.

    Returns:
        Absolute path to the generated .mp3 file.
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
        logger.info(
            "Generating TTS (edge-tts, %s) for %s (%d chars)...",
            VOICE, city, len(clean_script),
        )

        await _generate_edge_tts(clean_script, mp3_path)

        file_size_kb = os.path.getsize(mp3_path) / 1024
        logger.info("Generated voice note: %s (%.1f KB)", mp3_path, file_size_kb)
        return mp3_path

    except Exception as e:
        logger.error("TTS generation failed for %s: %s", city, e)
        # Clean up partial file
        if os.path.exists(mp3_path):
            os.remove(mp3_path)
        raise RuntimeError(f"TTS generation failed: {e}") from e
