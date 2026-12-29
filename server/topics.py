"""Messages of a person go to their own topic in the operators' group."""
import logging
import typing as ty
import unicodedata

from aiogram import Bot as AioBot
from aiogram import types
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from redis.exceptions import LockError

from locales.locale import _
from zhugram.models.models import Bot, GroupChat, PersonTopic
from server.errors import describe, is_chat_not_found, is_not_modified, is_thread_closed, is_thread_missing
from server.operators import side_job
from server.storage import redis, remember_author

_logger = logging.getLogger(__name__)

_MAX_NAME = 128  # the limit of Telegram
_MAX_TEXT = 4093
_REQUEST_TIMEOUT = 30  # seconds for a request inside the lock
_LOCK_TIMEOUT = 90  # longer than the work inside, or two topics may appear
_NOTICE_INTERVAL = 24 * 60 * 60  # seconds
_BLANK_LETTERS = "\u115f\u1160\u2800\u3164\uffa0"  # look like nothing, but are letters or symbols for Unicode


class TopicsUnavailable(Exception):
    """The message has to go to the group without a topic"""


async def active_group(db_bot: Bot) -> ty.Optional[GroupChat]:
    """The group where the bot keeps topics, or None if topics are off"""
    return await db_bot.group_chat if db_bot.enable_topics else None


def topic_name(chat: types.Chat) -> str:
    name = " ".join((chat.full_name or "").split())
    is_visible = any(char not in _BLANK_LETTERS and unicodedata.category(char)[0] not in "CZM" for char in name)
    return name[:_MAX_NAME] if is_visible else f"ID {chat.id}"


async def deliver(message: types.Message, db_bot: Bot, group: GroupChat, tag: ty.Optional[str],
                  info: ty.Optional[str]) -> None:
    """Put the message in the topic of its author. `info` is shown once, at the top of a new topic"""
    topic = await _get_topic(message, db_bot, group, info)
    if topic.is_closed:
        await _reopen(message.bot, topic, group.chat_id)
    try:
        await _place(message, db_bot, group, topic, tag)
        return
    except TelegramBadRequest as err:
        if is_thread_missing(err):
            topic = await _get_topic(message, db_bot, group, info, missing_thread=topic.thread_id)
        elif is_thread_closed(err):
            await _reopen(message.bot, topic, group.chat_id)
        else:
            _give_up_on_topics(err)

    try:
        await _place(message, db_bot, group, topic, tag)
    except TelegramBadRequest as err:
        _give_up_on_topics(err)


async def close(tg_bot: AioBot, topic: PersonTopic, chat_id: int) -> bool:
    """Close the topic until the next message of the person. False if Telegram refused"""
    topic.is_closed = True  # before the request: a message that comes meanwhile resets it
    await topic.save(update_fields=["is_closed"])
    try:
        await tg_bot.close_forum_topic(chat_id, topic.thread_id)
    except TelegramAPIError as err:
        if not is_not_modified(err):
            _logger.error("Failed to close a topic of bot %s: %s", topic.bot_id, describe(err))
            topic.is_closed = False
            await topic.save(update_fields=["is_closed"])
            return False
    await topic.refresh_from_db(fields=["is_closed"])
    if not topic.is_closed:  # that message must not stay unnoticed in a closed topic
        await _reopen(tg_bot, topic, chat_id)
    return True


async def notify_unavailable(tg_bot: AioBot, db_bot: Bot, group: GroupChat) -> None:
    """Tell the operators, at most once a day, why messages come without topics"""
    key = f"topic_notice_{db_bot.pk}_{group.chat_id}"
    if not await redis().set(key, 1, nx=True, ex=_NOTICE_INTERVAL):
        return
    try:
        await tg_bot.send_message(group.chat_id, _(
            "Не удаётся доставить сообщение в тему. Проверьте, что в группе включены темы, а бот — администратор с "
            "правом управлять темами. Пока сообщения приходят сюда: чтобы ответить, используйте «Ответить»."))
    except TelegramAPIError as err:
        await redis().delete(key)
        _logger.error("Failed to tell about topics of bot %s: %s", db_bot.pk, describe(err))


def _give_up_on_topics(err: TelegramBadRequest) -> ty.NoReturn:
    if is_chat_not_found(err):
        raise err
    raise TopicsUnavailable(str(err)) from err


async def _get_topic(message: types.Message, db_bot: Bot, group: GroupChat, info: ty.Optional[str],
                     missing_thread: ty.Optional[int] = None) -> PersonTopic:
    """Find or create the topic. Telegram has no topic `missing_thread` any more: it needs a replacement"""
    async def find() -> ty.Optional[PersonTopic]:
        return await PersonTopic.get_or_none(bot=db_bot, group_chat=group, telegram_id=message.chat.id)

    topic = await find()
    if topic and topic.thread_id != missing_thread:
        return topic

    # Two servers may handle the first messages of one person at the same time
    lock = redis().lock(f"topic_lock_{db_bot.pk}_{group.chat_id}_{message.chat.id}", timeout=_LOCK_TIMEOUT,
                        blocking_timeout=_LOCK_TIMEOUT + 5)
    if not await lock.acquire():
        raise TopicsUnavailable("the lock is busy")
    try:
        topic = await find()
        if topic and topic.thread_id != missing_thread:
            return topic
        try:
            created = await message.bot.create_forum_topic(group.chat_id, topic_name(message.chat),
                                                           request_timeout=_REQUEST_TIMEOUT)
        except TelegramBadRequest as err:
            _give_up_on_topics(err)
        if topic:
            topic.thread_id, topic.is_closed = created.message_thread_id, False
            await topic.save(update_fields=["thread_id", "is_closed"])
        else:
            topic = await PersonTopic.create(bot=db_bot, group_chat=group, telegram_id=message.chat.id,
                                             thread_id=created.message_thread_id)
        if info:
            await side_job(message.bot.send_message(group.chat_id, info, message_thread_id=topic.thread_id,
                                                    request_timeout=_REQUEST_TIMEOUT))
        return topic
    finally:
        try:
            await lock.release()
        except LockError:  # it has expired
            pass


async def _reopen(tg_bot: AioBot, topic: PersonTopic, chat_id: int) -> None:
    try:
        await tg_bot.reopen_forum_topic(chat_id, topic.thread_id)
    except TelegramBadRequest as err:
        if not is_not_modified(err):
            return  # an administrator can write to a closed topic, and other problems show up on delivery
    topic.is_closed = False
    await topic.save(update_fields=["is_closed"])


async def _place(message: types.Message, db_bot: Bot, group: GroupChat, topic: PersonTopic,
                 tag: ty.Optional[str]) -> None:
    thread_id = topic.thread_id
    if tag and message.content_type == types.ContentType.TEXT and len(message.text) + len(tag) < _MAX_TEXT:
        sent = await message.bot.send_message(group.chat_id, f"{message.text}\n\n{tag}", message_thread_id=thread_id)
        await side_job(remember_author(db_bot, group.chat_id, sent, message))
        return

    try:
        sent = await message.copy_to(group.chat_id, message_thread_id=thread_id)
    except TelegramBadRequest as err:
        if is_thread_missing(err) or is_thread_closed(err) or is_chat_not_found(err):
            raise
        sent = await message.forward(group.chat_id, message_thread_id=thread_id)  # some messages cannot be copied
    # Replies in the topic work without this. It is for the case when the owner turns topics off in the group
    await side_job(remember_author(db_bot, group.chat_id, sent, message))
    if tag:
        await side_job(message.bot.send_message(group.chat_id, tag, message_thread_id=thread_id))
