"""The only test file that knows the aiogram version."""
import asyncio
import importlib
from contextlib import contextmanager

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
        # In a task of its own, as in polling: the state filter remembers the state in a context variable
        await asyncio.create_task(dp.process_update(types.Update(**update)))
    finally:
        await bot.session.close()  # the session belongs to the event loop of the current test


def forget_dialogs() -> None:
    """Drop the dialog states of the Olgram bot: they live in memory, shared by all tests"""
    from olgram.router import dp
    dp.storage.data.clear()


@contextmanager
def limited_access(admin_ids):
    """Inside the block only `admin_ids` may use the Olgram bot, as with ADMIN_ID set in main.py"""
    from olgram.router import dp
    from olgram.utils.permissions import AccessMiddleware

    middleware = AccessMiddleware(admin_ids)
    dp.setup_middleware(middleware)
    try:
        yield
    finally:
        dp.middleware.applications.remove(middleware)
