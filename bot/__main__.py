import asyncio
import logging
import signal

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from bot.config import config
from bot.storage import init_db
from bot.handlers import router, monitor_loop, parser, _clean_stale_pending


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def _cleaner_loop():
    while True:
        await asyncio.sleep(60)
        _clean_stale_pending()


async def main():
    if not config.BOT_TOKEN:
        logger.error("BOT_TOKEN not set!")
        return

    bot = Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()

    await init_db()
    logger.info("Database initialized")

    dp.include_router(router)

    monitor_task = asyncio.create_task(monitor_loop(bot))
    cleaner_task = asyncio.create_task(_cleaner_loop())

    loop = asyncio.get_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda: None)
        except NotImplementedError:
            pass

    logger.info("Bot started polling")
    await dp.start_polling(bot)

    monitor_task.cancel()
    cleaner_task.cancel()
    for t in (monitor_task, cleaner_task):
        try:
            await t
        except asyncio.CancelledError:
            pass

    await parser.close()
    await bot.session.close()
    logger.info("Bot stopped")


if __name__ == "__main__":
    asyncio.run(main())
