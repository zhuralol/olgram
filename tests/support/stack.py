"""The only test file that knows the aiogram version."""
import importlib
from contextlib import contextmanager

from aiogram.client.telegram import PRODUCTION
from aiogram.types import Update
from aiohttp import web

from server.webhook import create_app

_CONSTRUCTOR_MODULES = ["menu", "bots", "start", "bot_actions", "info", "promo", "admin"]  # the order of main.py


def redirect_telegram(base_url: str) -> None:
    """Send all Bot API requests to `base_url`"""
    # A frozen dataclass, shared by all sessions
    object.__setattr__(PRODUCTION, "base", f"{base_url}/bot{{token}}/{{method}}")
    object.__setattr__(PRODUCTION, "file", f"{base_url}/file/bot{{token}}/{{path}}")


def relay_app() -> web.Application:
    return create_app()


def webhook_headers(bot) -> dict:
    """What Telegram adds to every request to the webhook of this bot"""
    return {"X-Telegram-Bot-Api-Secret-Token": bot.webhook_secret()}


async def feed_constructor(update: dict) -> None:
    """Pass an update to the Zhugram bot, as polling does"""
    # Imported here so that relay tests do not depend on the constructor
    from zhugram.router import bot, dp
    for name in _CONSTRUCTOR_MODULES:
        importlib.import_module(f"zhugram.commands.{name}")

    try:
        await dp.feed_update(bot, Update.model_validate(update, context={"bot": bot}))
    finally:
        await bot.session.close()  # the session belongs to the event loop of the current test


def forget_dialogs() -> None:
    """Drop the dialog states of the Zhugram bot: they live in memory, shared by all tests"""
    from zhugram.router import dp
    dp.storage.storage.clear()


def dialogs() -> list[dict]:
    """What the dialogs of the Zhugram bot remember"""
    from zhugram.router import dp
    return [record.data for record in dp.storage.storage.values()]


@contextmanager
def limited_access(admin_ids):
    """Inside the block only `admin_ids` may use the Zhugram bot, as with ADMIN_ID set in main.py"""
    from zhugram.router import dp
    from zhugram.utils.permissions import AccessMiddleware

    middleware = AccessMiddleware(admin_ids)
    observers = [dp.message, dp.callback_query]
    for observer in observers:
        observer.middleware.register(middleware)
    try:
        yield
    finally:
        for observer in observers:
            observer.middleware.unregister(middleware)
