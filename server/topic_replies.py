"""Messages and edits of operators in a group where topics are on.

An operator can edit a message while it is still being sent, or after it was kept as an internal comment. So Redis
remembers what happened to every message: "pending", "internal", "failed", or "sent" with the id of its file.
A message without a state was not meant for a person: its edits do nothing.
"""
import asyncio
import logging
import re
import typing as ty

from aiogram import types
from aiogram.exceptions import TelegramAPIError

from zhugram.models.models import Bot, GroupChat, PersonTopic
from zhugram.settings import ServerSettings
from server import topics
from server.albums import Album
from server.errors import describe, is_not_modified
from server.operators import (answer, count_outgoing, find_person_by_reply, get_translator, remember_copy, run_command,
                              send_to_person)
from server.storage import copy_key, redis

_logger = logging.getLogger(__name__)

_PENDING_LIFETIME = 10 * 60  # seconds
_WAIT_FOR_SENDING = 10  # seconds that an edit waits for the message itself
_POLL_INTERVAL = 0.2

_COMMAND = re.compile(r"/(\w+)(?:@(\w+))?(?:\s+(.*))?", re.DOTALL)
_INPUT_MEDIA = {
    "animation": types.InputMediaAnimation,  # before the document: an animation has both
    "audio": types.InputMediaAudio,
    "document": types.InputMediaDocument,
    "photo": types.InputMediaPhoto,
    "video": types.InputMediaVideo,
}


def is_in_topic(message: types.Message) -> bool:
    """Not in the General topic. Outside forums message_thread_id means a thread of replies"""
    return bool(message.is_topic_message)


def is_internal(message: types.Message) -> bool:
    return (message.text or message.caption or "").startswith("!")


def parse_command(text: ty.Optional[str], bot_username: str) -> ty.Optional[ty.Tuple[str, str]]:
    """The name and the argument of a command, or ("other", "") if it is for another bot"""
    match = _COMMAND.fullmatch(text or "")
    if not match:
        return None
    name, username, argument = match.groups(default="")
    if username and username.lower() != bot_username.lower():
        return "other", ""
    return (name, argument) if name in ("ban", "unban", "tag", "close") else None


async def register(message: types.Message, db_bot: Bot) -> None:
    """Call it before the answer to Telegram: the next update may be an edit of this message"""
    if not message.media_group_id:
        await _set_state(message, db_bot, "pending", _PENDING_LIFETIME)


async def handle_message(message: types.Message, db_bot: Bot, group: GroupChat) -> None:
    _ = get_translator(message)
    if is_internal(message) and not message.media_group_id:
        await _set_state(message, db_bot, "internal")  # no need to know the person
        return
    person_id = await _find_person(message, db_bot, group)
    if person_id is None:
        await redis().delete(_state_key(message, db_bot))
        if not is_in_topic(message) and _is_answer_to_bot(message) and not is_internal(message):
            await answer(message, _(
                "<i>Невозможно переслать сообщение: автор не найден (сообщение слишком старое?)</i>"),
                parse_mode="HTML")
    elif message.media_group_id:
        await _handle_album_part(message, db_bot, person_id)
    else:
        await _handle_single(message, db_bot, person_id)


async def handle_unsupported(message: types.Message, db_bot: Bot, group: GroupChat) -> None:
    _ = get_translator(message)
    if is_in_topic(message) and not is_internal(message) and await _find_person(message, db_bot, group) is not None:
        await message.reply(_("Этот тип сообщений нельзя переслать"))


async def handle_edit(message: types.Message, db_bot: Bot, group: GroupChat) -> None:
    if message.content_type == types.ContentType.LOCATION:
        return  # a live location: such an edit comes every few seconds
    if message.media_group_id:
        await _handle_album_edit(message, db_bot, group)
        return

    state = await _settled(lambda: redis().get(_state_key(message, db_bot)), "pending")
    if await redis().exists(copy_key(db_bot.pk, message)):
        if is_internal(message):
            await _take_back(message, db_bot)
        else:
            await _edit_copy(message, db_bot, state)
    elif state in ("internal", "failed"):
        if is_internal(message):
            await _set_state(message, db_bot, "internal")
            return
        person_id = await _find_person(message, db_bot, group)
        if person_id is not None:
            await _set_state(message, db_bot, "pending", _PENDING_LIFETIME)
            await _handle_single(message, db_bot, person_id)
    elif state:  # still being sent, or its copy is not known
        await _tell_edit_failed(message)


async def save_topic_state(message: types.Message, db_bot: Bot, is_closed: bool) -> None:
    """An operator closed or reopened a topic"""
    topic = await _find_topic(message, db_bot)
    if topic:
        topic.is_closed = is_closed
        await topic.save(update_fields=["is_closed"])


async def find_topic_person(message: types.Message, db_bot: Bot) -> ty.Optional[int]:
    """Whose topic this message is in"""
    topic = await _find_topic(message, db_bot) if is_in_topic(message) else None
    return topic.telegram_id if topic else None


async def _find_topic(message: types.Message, db_bot: Bot) -> ty.Optional[PersonTopic]:
    return await PersonTopic.get_or_none(bot=db_bot, group_chat__chat_id=message.chat.id,
                                         thread_id=message.message_thread_id)


def _is_answer_to_bot(message: types.Message) -> bool:
    target = message.reply_to_message
    return bool(target and target.from_user and target.from_user.id == message.bot.id)


async def _find_person(message: types.Message, db_bot: Bot, group: GroupChat) -> ty.Optional[int]:
    if message.from_user and message.from_user.is_bot and not message.sender_chat:
        return None  # another bot; an anonymous administrator is a bot too, but has sender_chat
    if is_in_topic(message):
        return await find_topic_person(message, db_bot)
    if _is_answer_to_bot(message):
        return await find_person_by_reply(db_bot, message.reply_to_message)
    return None


# ---- One message

async def _handle_single(message: types.Message, db_bot: Bot, person_id: int) -> None:
    _ = get_translator(message)
    command = parse_command(message.text, db_bot.name)
    if command:
        await redis().delete(_state_key(message, db_bot))
        name, argument = command
        thread_id = message.message_thread_id if is_in_topic(message) else None
        if name == "tag" and not db_bot.enable_tags:
            await answer(message, _("Теги выключены в настройках бота"), thread_id=thread_id)
        elif name == "close":
            await _close_topic(message, db_bot)
        elif name != "other":
            await run_command(name, argument, message, person_id, db_bot, thread_id)
        return
    await _send(message, db_bot, person_id)


async def _close_topic(message: types.Message, db_bot: Bot) -> None:
    _ = get_translator(message)
    topic = await _find_topic(message, db_bot) if is_in_topic(message) else None
    if not topic:
        await answer(message, _("Команда /close работает только в теме пользователя"))
    elif not await topics.close(message.bot, topic, message.chat.id):  # Telegram itself shows success
        await message.reply(_("Не удалось закрыть тему. Проверьте, что у бота есть право управлять темами"))


async def _send(message: types.Message, db_bot: Bot, person_id: int) -> ty.Optional[int]:
    """Returns the id of the copy"""
    _ = get_translator(message)
    copy_id = None
    try:
        copy_id = await send_to_person(message, person_id, db_bot)
    except TelegramAPIError as err:  # too many requests, no connection and so on
        _logger.error("Failed to send an answer of bot %s: %s", db_bot.pk, describe(err))
        await message.reply(_("<i>Невозможно переслать сообщение</i>"), parse_mode="HTML")
    finally:
        await _set_state(message, db_bot, _sent_state(message) if copy_id else "failed")
    return copy_id


async def _take_back(message: types.Message, db_bot: Bot) -> None:
    person_id, copy_id = await _get_copy(message, db_bot)
    try:
        await message.bot.delete_message(person_id, copy_id)
    except TelegramAPIError as err:
        await _tell_delete_failed(message, db_bot, err)
        return
    await redis().delete(copy_key(db_bot.pk, message))
    await _set_state(message, db_bot, "internal")


async def _edit_copy(message: types.Message, db_bot: Bot, state: ty.Optional[str]) -> None:
    person_id, copy_id = await _get_copy(message, db_bot)
    where = {"chat_id": person_id, "message_id": copy_id}
    kind, file = _file(message)
    new_state = _sent_state(message)
    try:
        if message.content_type == types.ContentType.TEXT:
            await message.bot.edit_message_text(message.text, entities=message.entities,
                                                link_preview_options=message.link_preview_options, **where)
        elif kind and state and state != new_state:
            media = _INPUT_MEDIA[kind](media=file.file_id, caption=message.caption,
                                       caption_entities=message.caption_entities)
            await message.bot.edit_message_media(media, **where)
        else:
            await message.bot.edit_message_caption(caption=message.caption, caption_entities=message.caption_entities,
                                                   **where)
    except TelegramAPIError as err:
        if not is_not_modified(err):
            _logger.error("Failed to edit an answer of bot %s: %s", db_bot.pk, describe(err))
            await _tell_edit_failed(message)
            return
    await _set_state(message, db_bot, new_state)


# ---- Albums

async def _handle_album_part(message: types.Message, db_bot: Bot, person_id: int) -> None:
    _ = get_translator(message)
    await _set_state(message, db_bot, _sent_state(message))  # which file it has; the album keeps the rest
    album = Album.of(db_bot.pk, message)
    decision = await album.add(message.message_id, is_internal(message))
    if not decision:
        parts = await album.gather()
        if parts:
            await _send_album(message, db_bot, person_id, album, parts)
    elif decision != "internal":
        if is_internal(message):
            await message.reply(_(
                "Комментарий пришёл позже альбома: остальные файлы уже отправлены"))
        else:
            copy_id = await _send(message, db_bot, person_id)
            if copy_id:
                await album.remember_copies(person_id, [copy_id])


async def _send_album(message: types.Message, db_bot: Bot, person_id: int, album: Album, parts: ty.List[int]) -> None:
    _ = get_translator(message)
    try:
        copies = await message.bot.copy_messages(person_id, message.chat.id, parts)
    except TelegramAPIError as err:
        _logger.error("Failed to send an album of bot %s: %s", db_bot.pk, describe(err))
        await album.decide("failed")
        await message.reply(_("<i>Невозможно переслать сообщение</i>"), parse_mode="HTML")
        return
    except BaseException:
        await album.decide("failed")
        raise

    copy_ids = [copy.message_id for copy in copies]
    if copy_ids:
        await album.remember_copies(person_id, copy_ids)
    if len(copy_ids) == len(parts):  # otherwise nobody knows which copy belongs to which part
        for part, copy_id in zip(parts, copy_ids):
            await remember_copy(db_bot, message.model_copy(update={"message_id": part}), person_id, copy_id)
    await album.decide("sent" if copy_ids else "failed")
    if len(copy_ids) < len(parts):
        await message.reply(_("Часть альбома не удалось отправить"))
    await count_outgoing(db_bot, len(copy_ids))


async def _handle_album_edit(message: types.Message, db_bot: Bot, group: GroupChat) -> None:
    album = Album.of(db_bot.pk, message)
    decision = await _settled(lambda: album.edit(message.message_id, is_internal(message)), "sending")
    if decision in ("internal", "failed"):
        person_id = await _find_person(message, db_bot, group)
        parts = await album.take_unsent() if person_id is not None else []
        if parts:
            await _send_album(message, db_bot, person_id, album, parts)
    elif decision == "sent":
        if is_internal(message):
            await _take_back_album(message, db_bot, album)
        elif await redis().exists(copy_key(db_bot.pk, message)):
            await _edit_copy(message, db_bot, await redis().get(_state_key(message, db_bot)))
        else:
            await _tell_edit_failed(message)
    elif decision == "sending":
        await _tell_edit_failed(message)
    # "gathering": the album will be judged by the new caption. "unknown": it was not meant for a person


async def _take_back_album(message: types.Message, db_bot: Bot, album: Album) -> None:
    person_id, copy_ids = await album.copies()
    if not copy_ids:
        await _tell_edit_failed(message)
        return
    try:
        await message.bot.delete_messages(person_id, copy_ids)
    except TelegramAPIError as err:
        await _tell_delete_failed(message, db_bot, err)
        return
    await album.forget_copies()
    await album.decide("internal")


# ---- State

def _state_key(message: types.Message, db_bot: Bot) -> str:
    return f"tm_{db_bot.pk}_{message.chat.id}_{message.message_id}"


async def _set_state(message: types.Message, db_bot: Bot, state: str, lifetime: ty.Optional[int] = None) -> None:
    await redis().set(_state_key(message, db_bot), state,
                      px=lifetime * 1000 if lifetime else ServerSettings.redis_timeout_ms())


async def _settled(read: ty.Callable[[], ty.Awaitable[ty.Optional[str]]], unsettled: str) -> ty.Optional[str]:
    """Wait while the state is `unsettled`, but not for ever"""
    deadline = asyncio.get_running_loop().time() + _WAIT_FOR_SENDING
    while True:
        state = await read()
        if state != unsettled or asyncio.get_running_loop().time() > deadline:
            return state
        await asyncio.sleep(_POLL_INTERVAL)


async def _get_copy(message: types.Message, db_bot: Bot) -> ty.Tuple[int, int]:
    person_id, copy_id = (await redis().get(copy_key(db_bot.pk, message))).split(";")
    return int(person_id), int(copy_id)


def _file(message: types.Message) -> ty.Tuple[ty.Optional[str], ty.Any]:
    for kind in _INPUT_MEDIA:
        file = getattr(message, kind)
        if file:
            return kind, file[-1] if kind == "photo" else file
    return None, None


def _sent_state(message: types.Message) -> str:
    file = _file(message)[1]
    return f"sent {file.file_unique_id}" if file else "sent"


async def _tell_edit_failed(message: types.Message) -> None:
    _ = get_translator(message)
    await message.reply(_("Не удалось изменить сообщение у пользователя"))


async def _tell_delete_failed(message: types.Message, db_bot: Bot, err: TelegramAPIError) -> None:
    _ = get_translator(message)
    _logger.error("Failed to delete an answer of bot %s: %s", db_bot.pk, describe(err))
    await message.reply(_("Не удалось удалить сообщение у пользователя"))
