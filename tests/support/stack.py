"""The only test file that knows the aiogram version."""
import importlib

import aiogram.bot.api
from aiogram import Bot, Dispatcher, types
from aiohttp import web

from server import custom

_CONSTRUCTOR_MODULES = ["menu", "bots", "start", "bot_actions", "info", "promo", "admin"]  # the order of main.py


def redirect_telegram(base_url: str) -> None:
    """Send all Bot API requests to `base_url`"""
    server = aiogram.bot.api.TELEGRAM_PRODUCTION  # a frozen dataclass, shared by all bots
    object.__setattr__(server, "base", f"{base_url}/bot{{token}}/{{method}}")
    object.__setattr__(server, "file", f"{base_url}/file/bot{{token}}/{{path}}")


def relay_app() -> web.Application:
    app = web.Application()
    app.router.add_route("*", r"/{name}", custom.CustomRequestHandler, name="webhook_handler")
    return app


async def feed_constructor(update: dict) -> None:
    """Pass an update to the Olgram bot, as polling does"""
    # Imported here so that relay tests do not depend on the constructor
    from olgram.router import bot, dp
    for name in _CONSTRUCTOR_MODULES:
        importlib.import_module(f"olgram.commands.{name}")

    Dispatcher.set_current(dp)
    Bot.set_current(bot)
    try:
        await dp.process_update(types.Update(**update))
    finally:
        await bot.session.close()  # the session belongs to the event loop of the current test
