import asyncio
import logging
import signal
import sys
from telegram import Bot
from config import get_settings
from scheduler import set_bot, start_scheduler, stop_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(name)-20s | %(levelname)-7s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("khabar.worker")

async def main():
    logger.info("Initializing Khabar AI Scheduler Worker...")
    settings = get_settings()
    bot = Bot(token=settings.TELEGRAM_TOKEN)
    set_bot(bot)
    
    start_scheduler()
    
    # Run forever
    stop_event = asyncio.Event()

    def handle_sigterm(*args):
        logger.info("Received termination signal, shutting down...")
        stop_scheduler()
        stop_event.set()

    signal.signal(signal.SIGINT, handle_sigterm)
    signal.signal(signal.SIGTERM, handle_sigterm)
    
    logger.info("Scheduler worker is running. Press Ctrl+C to stop.")
    await stop_event.wait()
    logger.info("Scheduler worker has gracefully shut down.")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
