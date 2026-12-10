import asyncio
import logging
import os

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand
from aiohttp import web

import database as db
from config import BOT_TOKEN
from handlers import get_router
from scheduler import run_ticker

log = logging.getLogger("main")


async def health(request):
    return web.Response(text="OK")


async def start_web():
    """Render uchun kichik veb-server (port ochiq bo'lishi shart)."""
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000")))
    await site.start()


async def keep_alive():
    """Har 10 daqiqada o'z manziliga so'rov yuborib, botni uyg'oq tutadi."""
    url = os.getenv("RENDER_EXTERNAL_URL")
    if not url:
        log.info("RENDER_EXTERNAL_URL yo'q, keep_alive o'chirilgan (lokal ishga tushirish).")
        return
    while True:
        await asyncio.sleep(600)
        try:
            timeout = aiohttp.ClientTimeout(total=20)
            async with aiohttp.ClientSession(timeout=timeout) as s:
                async with s.get(url) as r:
                    await r.read()
            log.info("keep_alive: OK")
        except Exception as e:
            log.warning("keep_alive xatosi: %s", e)


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN topilmadi. .env faylini yarating (.env.example ga qarang).")
    await db.init()
    await start_web()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(get_router())
    await bot.set_my_commands([BotCommand(command="start", description="Botni ishga tushirish"),
                               BotCommand(command="cancel", description="Bekor qilish")])
    ticker = asyncio.create_task(run_ticker(bot))
    pinger = asyncio.create_task(keep_alive())
    try:
        await dp.start_polling(bot)
    finally:
        ticker.cancel()
        pinger.cancel()
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())