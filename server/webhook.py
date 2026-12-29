"""HTTP side of the relay server: from a webhook request to the dispatcher."""
import asyncio
import hmac
import json
import logging
import typing as ty
from uuid import UUID
from weakref import WeakValueDictionary

from aiogram import Bot as AioBot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.methods import TelegramMethod
from aiogram.types import Update
from aiogram.utils.token import TokenValidationError
from aiohttp import web
from pydantic import ValidationError

from zhugram.models.models import Bot
from server.custom import build_dispatcher
from server.errors import describe

_logger = logging.getLogger(__name__)

_ANSWER_TIMEOUT = 55  # seconds; Telegram gives up on an answer after 60
_FINISH_TIMEOUT = 30  # seconds that running tasks get when the server stops
_MAX_CONNECTIONS = 1000  # to Telegram, for all bots together
_RELAYS_PER_BOT = 20  # at once, so that a busy bot does not take the connections of others
_SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
_DNS_CACHE_LIFETIME = 10  # seconds, as aiohttp does by default; aiogram 3 sets an hour


class _TelegramSession(AiohttpSession):
    """Opens a connection for every request.

    Telegram may close an idle connection just when the next request is sent on it. Nobody repeats that request, so
    the message would be lost. aiogram has no public parameter for this and for the lifetime of DNS answers.
    """

    def __init__(self):
        super().__init__(limit=_MAX_CONNECTIONS)
        self._connector_init.update(force_close=True, ttl_dns_cache=_DNS_CACHE_LIFETIME)


class _WebhookHandler:
    """Passes updates to the dispatcher. All bots share one HTTP session.

    Telegram sends the next update of a bot only after the answer, so the answer waits for the handlers: a migrated
    chat id, for example, is saved before the first message with it comes. Only the relay of messages does not hold
    the answer: message_handler gives it to `background`.
    """

    def __init__(self):
        self._dispatcher = build_dispatcher()
        self._session = _TelegramSession()
        self._tasks: ty.Set[asyncio.Task] = set()
        # By bot id. An entry lives as long as some relay of the bot refers to it
        self._relay_slots: ty.MutableMapping[int, asyncio.Semaphore] = WeakValueDictionary()

    async def handle(self, request: web.Request) -> web.Response:
        db_bot = await _find_bot(request.match_info["code"])
        if db_bot is None:
            raise web.HTTPNotFound()
        if not _is_from_telegram(request, db_bot):
            # Telegram keeps a refused update and sends it again, so it is not lost if the webhook is updated soon
            _logger.warning("Refused an update for bot %s: no valid secret", db_bot.id)
            raise web.HTTPForbidden()
        try:
            bot = AioBot(db_bot.decrypted_token(), session=self._session)
        except (TokenValidationError, ValueError) as err:  # ValueError: the token cannot be decrypted
            _logger.error("Bot %s has an unusable token: %s", db_bot.id, type(err).__name__)
            raise web.HTTPNotFound()

        update = _parse_update(await request.read(), bot, db_bot)
        if update is not None:
            task = self._start(self._process(bot, db_bot, update), update, db_bot)
            done, _ = await asyncio.wait([task], timeout=_ANSWER_TIMEOUT)  # does not cancel the task
            if done and not task.result():
                raise web.HTTPInternalServerError()  # Telegram will send the update again
        return web.Response(text="ok")

    async def close(self, _app: web.Application) -> None:
        """Let the running tasks finish, then close the session they use"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _FINISH_TIMEOUT
        while self._tasks and loop.time() < deadline:  # a finished update may leave a relay behind
            await asyncio.wait(self._tasks, timeout=deadline - loop.time())
        if self._tasks:
            _logger.warning("%d tasks did not finish in time", len(self._tasks))
            for task in self._tasks:
                task.cancel()
            await asyncio.wait(self._tasks)
        await self._session.close()

    async def _process(self, bot: AioBot, db_bot: Bot, update: Update) -> None:
        def background(job: ty.Coroutine) -> None:
            slots = self._relay_slots.setdefault(db_bot.id, asyncio.Semaphore(_RELAYS_PER_BOT))
            self._start(_in_turn(slots, job), update, db_bot)

        result = await self._dispatcher.feed_update(bot, update, db_bot=db_bot, background=background)
        if isinstance(result, TelegramMethod):
            # aiogram 2 put the method in the webhook answer, so its failure did not make Telegram repeat the update
            await _succeeds(bot(result), update, db_bot)

    def _start(self, job: ty.Coroutine, update: Update, db_bot: Bot) -> asyncio.Task:
        task = asyncio.create_task(_succeeds(job, update, db_bot))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task


async def _in_turn(slots: asyncio.Semaphore, job: ty.Coroutine) -> None:
    try:
        async with slots:
            await job
    finally:
        job.close()  # if the turn never came


async def _succeeds(job: ty.Coroutine, update: Update, db_bot: Bot) -> bool:
    """Wait for the job and log its failure"""
    try:
        await job
        return True
    except Exception as err:
        _logger.error("Update %s of bot %s failed: %s", update.update_id, db_bot.id, describe(err))
    return False


async def _find_bot(code: str) -> ty.Optional[Bot]:
    try:
        uuid = UUID(code)
    except ValueError:
        return None
    return await Bot.filter(code=uuid).first()


def _is_from_telegram(request: web.Request, db_bot: Bot) -> bool:
    """The address of a webhook is not a secret, so an update proves its origin with the header"""
    received = request.headers.get(_SECRET_HEADER, "")
    return hmac.compare_digest(received.encode("utf-8", "surrogateescape"), db_bot.webhook_secret().encode())


def _parse_update(body: bytes, bot: AioBot, db_bot: Bot) -> ty.Optional[Update]:
    """None if this is not an update that aiogram knows: with any status but 200 Telegram would send it again"""
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise web.HTTPBadRequest()
    if not isinstance(data, dict):
        raise web.HTTPBadRequest()
    # Not Dispatcher.feed_raw_update: it logs exceptions in full, and they may quote messages
    try:
        return Update.model_validate(data, context={"bot": bot})
    except ValidationError as err:
        first = err.errors(include_url=False, include_context=False, include_input=False)[0]
        _logger.error("Dropped an invalid update for bot %s: %s at %s", db_bot.id, first["type"], first["loc"])
        return None


def create_app() -> web.Application:
    handler = _WebhookHandler()
    app = web.Application()
    app.router.add_post("/{code}", handler.handle)
    app.on_cleanup.append(handler.close)
    return app
