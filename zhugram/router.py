import json
import logging

from aiogram import Dispatcher, Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import ClientDecodeError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import GetUpdates
from aiogram.types import Update
from pydantic import ValidationError
from .settings import BotSettings

_logger = logging.getLogger(__name__)


class _ZhugramSession(AiohttpSession):
    """
    Пропускает обновления, которые aiogram не понимает (например, Telegram добавил что-то новое). Иначе aiogram
    запрашивал бы их снова и снова, и Zhugram не работал бы ни у кого
    """

    def __init__(self):
        super().__init__()
        self._connector_init["ttl_dns_cache"] = 10  # секунд, как в aiohttp; aiogram 3 помнит адреса час

    def check_response(self, bot, method, status_code, content):
        try:
            return super().check_response(bot, method, status_code, content)
        except ClientDecodeError as err:
            if not isinstance(method, GetUpdates) or not isinstance(err.original, ValidationError):
                raise
            answer = json.loads(content)
            if not isinstance(answer, dict) or not isinstance(answer.get("result"), list):
                raise
            answer["result"] = [_known_or_empty(update) for update in answer["result"]]
            return super().check_response(bot, method, status_code, json.dumps(answer))


def _known_or_empty(update: dict) -> dict:
    """Вместо непонятного обновления - пустое с тем же номером: по номеру aiogram подтвердит, что оно получено"""
    try:
        Update.model_validate(update)
        return update
    except ValidationError as err:
        first = err.errors(include_url=False, include_context=False, include_input=False)[0]
        _logger.error("Skipped update %s of Zhugram: %s at %s", update["update_id"], first["type"], first["loc"])
        return {"update_id": update["update_id"]}


bot = Bot(BotSettings.token(), session=_ZhugramSession())
dp = Dispatcher(storage=MemoryStorage())
