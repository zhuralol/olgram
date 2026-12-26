"""HTTP side of the relay server: from a webhook request to the dispatcher."""
import asyncio
import json
import logging
import traceback
import typing as ty
from uuid import UUID

from aiogram import Bot as AioBot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramAPIError
from aiogram.methods import TelegramMethod
from aiogram.types import Update
from aiogram.utils.token import TokenValidationError
from aiohttp import web
from pydantic import ValidationError

from olgram.models.models import Bot
from server.custom import build_dispatcher

_logger = logging.getLogger(__name__)

_FINISH_TIMEOUT = 30  # seconds that running handlers get when the server stops


class _WebhookHandler:
    """Answers Telegram at once and processes updates in background tasks. All bots share one HTTP session"""

    def __init__(self):
        self._dispatcher = build_dispatcher()
        self._session = AiohttpSession()
        self._tasks: ty.Set[asyncio.Task] = set()

    async def handle(self, request: web.Request) -> web.Response:
        db_bot = await _find_bot(request.match_info["code"])
        if db_bot is None:
            raise web.HTTPNotFound()
        try:
            bot = AioBot(db_bot.decrypted_token(), session=self._session)
        except (TokenValidationError, ValueError) as err:  # ValueError: the token cannot be decrypted
            _logger.error("Bot %s has an unusable token: %s", db_bot.id, type(err).__name__)
            raise web.HTTPNotFound()

        task = asyncio.create_task(self._process(bot, db_bot, _parse_json(await request.read())))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return web.Response(text="ok")

    async def close(self, _app: web.Application) -> None:
        """Let the running handlers finish, then close the session they use"""
        if self._tasks:
            _, unfinished = await asyncio.wait(self._tasks, timeout=_FINISH_TIMEOUT)
            if unfinished:
                _logger.warning("%d updates were not processed in time", len(unfinished))
                for task in unfinished:
                    task.cancel()
                await asyncio.wait(unfinished)
        await self._session.close()

    async def _process(self, bot: AioBot, db_bot: Bot, data: dict) -> None:
        # Logs must not contain messages, and the text of an exception may quote them. So Update is parsed here
        # and not by Dispatcher.feed_raw_update, which logs exceptions in full
        try:
            update = Update.model_validate(data, context={"bot": bot})
        except ValidationError as err:
            first = err.errors(include_url=False, include_context=False, include_input=False)[0]
            _logger.error("Dropped an invalid update for bot %s: %s at %s", db_bot.id, first["type"], first["loc"])
            return

        try:
            result = await self._dispatcher.feed_update(bot, update, db_bot=db_bot)
            if isinstance(result, TelegramMethod):
                await bot(result)
        except TelegramAPIError as err:
            _logger.error("Update %s of bot %s failed: %s", update.update_id, db_bot.id, err)
        except Exception as err:
            _logger.error("Update %s of bot %s failed: %s\n%s", update.update_id, db_bot.id, type(err).__name__,
                          "".join(traceback.format_tb(err.__traceback__)))


async def _find_bot(code: str) -> ty.Optional[Bot]:
    try:
        uuid = UUID(code)
    except ValueError:
        return None
    return await Bot.filter(code=uuid).first()


def _parse_json(body: bytes) -> dict:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise web.HTTPBadRequest()
    if not isinstance(data, dict):
        raise web.HTTPBadRequest()
    return data


def create_app() -> web.Application:
    handler = _WebhookHandler()
    app = web.Application()
    app.router.add_post("/{code}", handler.handle)
    app.on_cleanup.append(handler.close)
    return app
