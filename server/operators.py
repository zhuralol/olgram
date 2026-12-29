"""What operators can do with a person's message, in topics and without them."""
import logging
import typing as ty

from aiogram import types
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from tortoise.expressions import F

from locales.locale import _, translators
from zhugram.models.models import BannedUser, Bot
from zhugram.settings import ServerSettings
from server.errors import is_message_error, is_unreachable
from server.language import language_base
from server.storage import copy_key, find_author, redis, tag_key

_logger = logging.getLogger(__name__)


def get_translator(message: types.Message) -> ty.Callable:
    if not message.from_user:
        return _
    return translators.get(language_base(message.from_user.language_code), _)


async def answer(message: types.Message, text: str, parse_mode: ty.Optional[str] = None,
                 thread_id: ty.Optional[int] = None):
    """Unlike message.answer(), writes to the General topic if the group has topics and no thread is given"""
    await message.bot.send_message(message.chat.id, text, parse_mode=parse_mode, message_thread_id=thread_id)


async def side_job(job: ty.Awaitable):
    """Wait for work whose failure must not stop the relay"""
    try:
        await job
    except Exception as err:
        _logger.error(f"(exception in a side job) {type(err).__name__}")


async def find_person_by_reply(bot: Bot, target: types.Message) -> ty.Optional[int]:
    """Who gets the answer to this message of the bot"""
    author = await find_author(bot, target)
    if author:
        return int(author)
    return target.forward_from_chat.id if target.forward_from_chat else None


async def run_command(name: str, argument: str, message: types.Message, person_id: int, bot: Bot,
                      thread_id: ty.Optional[int] = None):
    """Commands: ban, unban and tag"""
    _ = get_translator(message)
    if name == "ban":
        await BannedUser.get_or_create(telegram_id=person_id, bot=bot)
        text = _("Пользователь заблокирован")
    elif name == "unban":
        banned_user = await bot.banned_users.filter(telegram_id=person_id).first()
        if banned_user:
            await banned_user.delete()
            text = _("Пользователь разбанен")
        else:
            text = _("Пользователь не был забанен")
    else:
        tag = argument[:20].strip()
        if tag:
            await redis().set(tag_key(bot.pk, person_id), tag, px=ServerSettings.redis_timeout_ms())
            text = _("Тег выставлен")
        else:
            await redis().delete(tag_key(bot.pk, person_id))
            text = _("Тег убран")
    await answer(message, text, thread_id=thread_id)


async def send_to_person(message: types.Message, person_id: int, bot: Bot) -> ty.Optional[int]:
    """Copy the operator's message to the person. Returns the id of the copy, or None after an error message"""
    _ = get_translator(message)
    try:
        copy = await message.copy_to(person_id)
    except TelegramAPIError as err:
        if is_message_error(err) or is_unreachable(err):
            await message.reply(_("<i>Невозможно переслать сообщение (автор заблокировал бота?)</i>"),
                                parse_mode="HTML")
            return None
        if isinstance(err, TelegramBadRequest):
            _logger.error(f"(exception on copying) {err}")
            await message.reply(_("<i>Невозможно переслать сообщение</i>"), parse_mode="HTML")
            return None
        raise

    await side_job(remember_copy(bot, message, person_id, copy.message_id))
    await count_outgoing(bot)
    return copy.message_id


async def remember_copy(bot: Bot, message: types.Message, person_id: int, copy_id: int):
    await redis().set(copy_key(bot.pk, message), f"{person_id};{copy_id}", px=ServerSettings.redis_timeout_ms())


async def count_outgoing(bot: Bot, count: int = 1):
    bot.outgoing_messages_count = F("outgoing_messages_count") + count
    await bot.save(update_fields=["outgoing_messages_count"])
