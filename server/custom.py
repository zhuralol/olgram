import logging
import typing as ty

from aiogram import Dispatcher, F as Magic
from aiogram import types
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.methods import SendMessage
from tortoise.expressions import F

from locales.locale import _
from zhugram.models.models import (Bot, GroupChat, BotStartMessage, BotSecondMessage, MailingUser,
                                   PersonTopic)
from zhugram.settings import ServerSettings
from server import topic_replies, topics
from server.errors import is_chat_not_found, is_unreachable
from server.inlines import inline_handler
from server.language import language_tag
from server.operators import answer, find_person_by_reply, get_translator, run_command, send_to_person, side_job
from server.storage import close_redis, copy_key, init_redis, redis, remember_author, tag_key  # noqa: F401

_logger = logging.getLogger(__name__)
_logger.setLevel(logging.INFO)

_RELAYED_TYPES = {
    types.ContentType.TEXT,
    types.ContentType.CONTACT,
    types.ContentType.ANIMATION,
    types.ContentType.AUDIO,
    types.ContentType.DOCUMENT,
    types.ContentType.PHOTO,
    types.ContentType.LIVE_PHOTO,  # such a message has a photo too, and aiogram 2 saw only the photo
    types.ContentType.STICKER,
    types.ContentType.VIDEO,
    types.ContentType.VOICE,
    types.ContentType.LOCATION,
    types.ContentType.VIDEO_NOTE,
}

_UNSUPPORTED_TYPES = {
    types.ContentType.POLL,
    types.ContentType.VENUE,
    types.ContentType.DICE,
    types.ContentType.GAME,
    types.ContentType.STORY,
    types.ContentType.INVOICE,
    types.ContentType.PAID_MEDIA,
    types.ContentType.CHECKLIST,
    types.ContentType.GIVEAWAY,
}

# Starts a relay that the webhook answer does not wait for
Background = ty.Callable[[ty.Coroutine], None]


def _thread_unique_id(bot_id: int, chat_id: int) -> str:
    return f"thread_{bot_id}_{chat_id}"


def _last_message_uid(bot_id: int, chat_id: int) -> str:
    return f"lm_{bot_id}_{chat_id}"


def _antiflood_marker_uid(bot_id: int, chat_id: int) -> str:
    return f"af_{bot_id}_{chat_id}"


def _hidden_forward_sender(message: types.Message) -> ty.Optional[str]:
    return getattr(message.forward_origin, "sender_user_name", None) or message.forward_sender_name


def _reply_to(message_id: ty.Union[int, str]) -> types.ReplyParameters:
    return types.ReplyParameters(message_id=int(message_id))


def _on_security_policy(message: types.Message, bot, has_topic: bool):
    _ = get_translator(message)
    if has_topic:
        text = _("<b>Политика конфиденциальности</b>\n\n"
                 "Этот бот не хранит ваши сообщения, имя пользователя и @username. При отправке сообщения (кроме "
                 "команд /start и /security_policy) ваш идентификатор пользователя сохраняется в базе данных "
                 "бессрочно, чтобы ваша переписка с оператором оставалась в одном месте.\n\n"
                 "Оператор <b>видит</b> ваше имя.\n\n")
    else:
        text = _("<b>Политика конфиденциальности</b>\n\n"
                 "Этот бот не хранит ваши сообщения, имя пользователя и @username. При отправке сообщения (кроме "
                 "команд /start и /security_policy) ваш идентификатор пользователя записывается в кеш и удаляется из "
                 "него через 180 дней после вашего последнего сообщения. Этот идентификатор используется для общения "
                 "с оператором. Если оператор заблокирует вас, идентификатор останется в базе данных до разблокировки "
                 "или удаления бота.\n\n")
    if bot.enable_tags:
        text += _("Оператор может добавить к вашему идентификатору короткую метку (тег), она хранится 180 дней.\n\n")
    if bot.enable_additional_info:
        text += _("При отправке сообщения (кроме команд /start и /security_policy) оператор <b>видит</b> ваши имя "
                  "пользователя, @username и идентификатор пользователя в силу настроек, которые оператор указал при "
                  "создании бота.\n\n")
    else:
        text += _("В зависимости от ваших настроек конфиденциальности Telegram, оператор может видеть ваш username, "
                  "имя пользователя и другую информацию.\n\n")

    if bot.enable_mailing:
        text += _("В этом боте включена массовая рассылка в силу настроек, которые оператор указал при создании бота. "
                  "Ваш идентификатор пользователя может быть записан в базу данных на долгое время")
    else:
        text += _("В этом боте нет массовой рассылки сообщений. Если она была включена раньше, ваш идентификатор "
                  "пользователя мог остаться в базе данных")

    return SendMessage(chat_id=message.chat.id,
                       text=text,
                       parse_mode="HTML")


def _user_info(message: types.Message, tag: ty.Optional[str]) -> str:
    user_info = _("Сообщение от пользователя ")
    user_info += message.from_user.full_name
    if message.from_user.username:
        user_info += " | @" + message.from_user.username
    user_info += f" | #ID{message.from_user.id}"
    if message.from_user.language_code:
        user_info += f" | lang: {language_tag(message.from_user.language_code)}"
    forward_sender = _hidden_forward_sender(message)
    if forward_sender:
        user_info += f" | fwd: {forward_sender}"
    if tag:
        user_info += f" | tag: {tag}"
    return user_info


async def send_user_message(message: types.Message, super_chat_id: int, bot, tag: str = ""):
    """Переслать сообщение от пользователя, добавлять к нему user info при необходимости"""
    if bot.enable_additional_info:
        tag = await redis().get(tag_key(bot.pk, message.from_user.id))
        user_info = _user_info(message, tag)

        # Добавлять информацию в конец текста
        if message.content_type == types.ContentType.TEXT \
                and len(message.text) + len(user_info) < 4093:  # noqa:E721
            new_message = await message.bot.send_message(super_chat_id, message.text + "\n\n" + user_info)
        else:  # Не добавлять информацию в конец текста, информация отдельным сообщением
            new_message = await message.bot.send_message(super_chat_id, text=user_info)
            new_message_2 = await message.copy_to(super_chat_id, reply_parameters=_reply_to(new_message.message_id))
            await remember_author(bot, super_chat_id, new_message_2, message)
    elif tag:
        # добавлять тег в конец текста
        if message.content_type == types.ContentType.TEXT and len(message.text) + len(tag) < 4093:
            new_message = await message.bot.send_message(super_chat_id, message.text + "\n\n" + tag)
        else:
            new_message = await message.bot.send_message(super_chat_id, text=tag)
            new_message_2 = await message.copy_to(super_chat_id, reply_parameters=_reply_to(new_message.message_id))
            await remember_author(bot, super_chat_id, new_message_2, message)
    else:
        try:
            new_message = await message.forward(super_chat_id)
        except TelegramBadRequest as err:
            if "message can't be forwarded" not in err.message.lower():
                raise
            new_message = await message.copy_to(super_chat_id)

    await remember_author(bot, super_chat_id, new_message, message)
    return new_message


async def send_to_superchat(is_super_group: bool, message: types.Message, super_chat_id: int, bot):
    """Пересылка сообщения от пользователя оператору (логика потоков сообщений)"""
    if bot.enable_tags:
        tag = await redis().get(tag_key(bot.pk, message.chat.id))
    else:
        tag = ""
    if tag:
        tag = str(tag)

    if is_super_group and bot.enable_threads:
        if bot.enable_thread_interrupt:
            thread_timeout = ServerSettings.thread_timeout_ms()
        else:
            thread_timeout = ServerSettings.redis_timeout_ms()
        thread_first_message = await redis().get(_thread_unique_id(bot.pk, message.chat.id))
        if thread_first_message:
            # переслать в супер-чат, отвечая на предыдущее сообщение
            try:
                if tag:
                    if message.content_type == types.ContentType.TEXT and len(message.text) + len(tag) < 4093:
                        new_message = await message.bot.send_message(
                            super_chat_id,
                            message.text + "\n\n" + tag,
                            reply_parameters=_reply_to(thread_first_message))
                    else:
                        new_message = await message.copy_to(super_chat_id,
                                                            reply_parameters=_reply_to(thread_first_message))
                        new_message_2 = await message.bot.send_message(
                            super_chat_id, reply_parameters=_reply_to(new_message.message_id), text=tag)
                        await remember_author(bot, super_chat_id, new_message_2, message)
                else:
                    new_message = await message.copy_to(super_chat_id, reply_parameters=_reply_to(thread_first_message))
                await remember_author(bot, super_chat_id, new_message, message)
            except TelegramBadRequest:
                new_message = await send_user_message(message, super_chat_id, bot, tag)
                await redis().set(
                    _thread_unique_id(bot.pk, message.chat.id), new_message.message_id, px=thread_timeout)
        else:
            # переслать супер-чат
            new_message = await send_user_message(message, super_chat_id, bot, tag)
            await redis().set(_thread_unique_id(bot.pk, message.chat.id), new_message.message_id,
                              px=ServerSettings.redis_timeout_ms())
    else:  # личные сообщения не поддерживают потоки сообщений: просто отправляем сообщение
        await send_user_message(message, super_chat_id, bot, tag)


async def _send_to_topic(message: types.Message, group: GroupChat, bot):
    """Переслать сообщение от пользователя в его тему, а если темы не работают - в группу без темы"""
    tag = await redis().get(tag_key(bot.pk, message.chat.id)) if bot.enable_tags else None
    info = _user_info(message, tag) if bot.enable_additional_info else None
    try:
        await topics.deliver(message, bot, group, tag, info)
    except topics.TopicsUnavailable as err:
        _logger.error("Topics of bot %s do not work: %s", bot.pk, err)
        await send_user_message(message, group.chat_id, bot, tag)
        await side_job(topics.notify_unavailable(message.bot, bot, group))


async def _increase_count(_bot):
    _bot.incoming_messages_count = F("incoming_messages_count") + 1
    await _bot.save(update_fields=["incoming_messages_count"])


async def handle_user_message(message: types.Message, super_chat_id: int, bot):
    """Обычный пользователь прислал сообщение в бот, нужно переслать его операторам"""
    _ = get_translator(message)
    is_super_group = super_chat_id < 0

    if bot.enable_mailing:
        await side_job(MailingUser.get_or_create(telegram_id=message.chat.id, bot=bot))

    # Проверить, не забанен ли пользователь
    banned = await bot.banned_users.filter(telegram_id=message.chat.id)
    if banned:
        return await answer(message, _("Вы заблокированы в этом боте"))

    # Проверить анти-флуд
    if bot.enable_antiflood:
        if await redis().get(_antiflood_marker_uid(bot.pk, message.chat.id)):
            return await answer(message, _("Слишком много сообщений, подождите одну минуту"))
        await redis().setex(_antiflood_marker_uid(bot.pk, message.chat.id), 60, 1)

    # Пересылаем сообщение в супер-чат
    try:
        group = await topics.active_group(bot)
        if group:
            await _send_to_topic(message, group, bot)
        else:
            await send_to_superchat(is_super_group, message, super_chat_id, bot)
    except TelegramRetryAfter:
        return await answer(message, _("Слишком много сообщений, подождите одну минуту"))
    except TelegramAPIError as err:
        if is_unreachable(err) or is_chat_not_found(err):
            return await answer(message, _("Не удаётся связаться с владельцем бота"))
        _logger.error(f"(exception on forwarding) {err}")
        return

    await side_job(_increase_count(bot))

    # И отправить пользователю специальный текст, если он указан и если давно не отправляли
    if bot.second_text:
        send_auto = not await redis().get(_last_message_uid(bot.pk, message.chat.id))
        await redis().setex(_last_message_uid(bot.pk, message.chat.id), 60 * 60 * 3, 1)
        if send_auto or bot.enable_always_second_message:
            text_obj = await BotSecondMessage.get_or_none(bot=bot, locale=language_tag(message.from_user.language_code))
            return await answer(message, text_obj.text if text_obj else bot.second_text, parse_mode="HTML")


async def handle_operator_message(message: types.Message, super_chat_id: int, bot):
    """Оператор написал что-то, нужно переслать сообщение обратно пользователю, или забанить его и т.д."""
    _ = get_translator(message)
    target = message.reply_to_message

    if target and not target.forum_topic_created:  # в теме каждое сообщение - "ответ" на её создание

        if target.from_user.id != message.bot.id:
            return  # нас интересуют только ответы на сообщения бота

        # В супер-чате кто-то ответил на сообщение пользователя, нужно переслать тому пользователю
        chat_id = await find_person_by_reply(bot, target) or await topic_replies.find_topic_person(message, bot)
        if not chat_id:
            return await answer(message, _("<i>Невозможно переслать сообщение: автор не найден (сообщение слишком "
                                           "старое?)</i>"), parse_mode="HTML")

        if message.text in ("/ban", "/unban"):
            return await run_command(message.text[1:], "", message, chat_id, bot)
        if bot.enable_tags and message.text and message.text.startswith("/tag"):
            return await run_command("tag", message.text.replace("/tag", ""), message, chat_id, bot)

        await send_to_person(message, chat_id, bot)

    elif super_chat_id > 0:
        # в супер-чате кто-то пишет сообщение сам себе, только для личных сообщений
        if bot.enable_mailing:
            await side_job(MailingUser.get_or_create(telegram_id=message.chat.id, bot=bot))
        await message.forward(super_chat_id)
        # И отправить пользователю специальный текст, если он указан
        if bot.second_text:
            return await answer(message, bot.second_text, parse_mode="HTML")


async def message_handler(message: types.Message, db_bot: Bot, background: Background):
    _ = get_translator(message)
    group = await topics.active_group(db_bot)
    is_operator = group and message.chat.id == group.chat_id

    if is_operator and topic_replies.is_in_topic(message):  # даже "/start" здесь - сообщение для пользователя
        await topic_replies.register(message, db_bot)
        background(topic_replies.handle_message(message, db_bot, group))
        return

    if message.text and message.text == "/start":
        # На команду start нужно ответить, не пересылая сообщение никуда
        try:
            locale = language_tag(message.from_user.language_code)
            text_obj = await BotStartMessage.get_or_none(bot=db_bot, locale=locale)
        except Exception:
            text_obj = None
        text = text_obj.text if text_obj else db_bot.start_text
        if db_bot.enable_olgram_text:
            text += _(ServerSettings.append_text())
        return SendMessage(chat_id=message.chat.id, text=text, parse_mode="HTML")

    if message.text and message.text == "/security_policy":
        # На команду security_policy нужно ответить, не пересылая сообщение никуда
        has_topic = group or await PersonTopic.exists(bot=db_bot, telegram_id=message.chat.id)
        return _on_security_policy(message, db_bot, has_topic)

    if is_operator:
        await topic_replies.register(message, db_bot)
        background(topic_replies.handle_message(message, db_bot, group))
        return

    super_chat_id = await db_bot.super_chat_id()

    if message.chat.id != super_chat_id:
        # Это обычный чат
        background(handle_user_message(message, super_chat_id, db_bot))
    else:
        # Это супер-чат
        background(handle_operator_message(message, super_chat_id, db_bot))


async def unsupported_message_handler(message: types.Message, db_bot: Bot, background: Background):
    """Такие сообщения бот не пересылает. Если включены темы, автор об этом узнает"""
    group = await topics.active_group(db_bot)
    if not group:
        return
    if message.chat.id == group.chat_id:
        background(topic_replies.handle_unsupported(message, db_bot, group))
    elif message.chat.type == "private":
        _ = get_translator(message)
        background(answer(message, _("Этот тип сообщений нельзя переслать")))


async def topic_state_handler(message: types.Message, db_bot: Bot):
    is_closed = message.content_type == types.ContentType.FORUM_TOPIC_CLOSED
    await topic_replies.save_topic_state(message, db_bot, is_closed)


async def edited_message_handler(message: types.Message, db_bot: Bot, background: Background):
    group = await topics.active_group(db_bot)
    if group:
        if message.chat.id == group.chat_id:
            background(topic_replies.handle_edit(message, db_bot, group))
            return
        if message.content_type == types.ContentType.LOCATION:
            return  # трансляция геопозиции меняется каждые несколько секунд
    data = await redis().get(copy_key(db_bot.pk, message))
    if not data or message.chat.id != await db_bot.super_chat_id():  # the operators may have moved to another chat
        return await message_handler(message, db_bot, background)
    chat_id, message_id = data.split(";")
    try:
        await message.bot.edit_message_text(message.text, chat_id=chat_id,
                                            message_id=int(message_id), entities=message.entities)
    except Exception:
        return await message_handler(message, db_bot, background)


async def receive_invite(message: types.Message, db_bot: Bot):
    for member in message.new_chat_members:
        if member.id == message.bot.id:
            chat, _ = await GroupChat.get_or_create(chat_id=message.chat.id,
                                                    defaults={"name": message.chat.full_name})
            chat.name = message.chat.full_name
            await chat.save()
            if chat not in await db_bot.group_chats.all():
                await db_bot.group_chats.add(chat)
            break


async def receive_group_create(message: types.Message, db_bot: Bot):
    chat, _ = await GroupChat.get_or_create(chat_id=message.chat.id,
                                            defaults={"name": message.chat.full_name})
    chat.name = message.chat.full_name
    await chat.save()
    if chat not in await db_bot.group_chats.all():
        await db_bot.group_chats.add(chat)


async def receive_left(message: types.Message, db_bot: Bot):
    if message.left_chat_member.id == message.bot.id:
        chat = await db_bot.group_chats.filter(chat_id=message.chat.id).first()
        if chat:
            await db_bot.group_chats.remove(chat)
            bot_group_chat = await db_bot.group_chat
            if bot_group_chat == chat:
                db_bot.group_chat = None
                await db_bot.save(update_fields=["group_chat_id"])


async def receive_inline(inline_query: types.InlineQuery, db_bot: Bot):
    _logger.info("inline handler")
    return await inline_handler(inline_query, db_bot)


async def receive_migrate(message: types.Message, db_bot: Bot):
    from_id = message.chat.id
    to_id = message.migrate_to_chat_id

    chats = await db_bot.group_chats.filter(chat_id=from_id)
    for chat in chats:
        chat.chat_id = to_id
        await chat.save(update_fields=["chat_id"])


def build_dispatcher() -> Dispatcher:
    """Handlers of feedback bots. One dispatcher serves them all: the bot's record comes in as `db_bot`"""
    dp = Dispatcher(disable_fsm=True)  # no dialogs here

    dp.message.register(message_handler, Magic.content_type.in_(_RELAYED_TYPES))
    dp.edited_message.register(edited_message_handler, Magic.content_type.in_(_RELAYED_TYPES))

    dp.message.register(receive_invite, Magic.content_type == types.ContentType.NEW_CHAT_MEMBERS)
    dp.message.register(receive_left, Magic.content_type == types.ContentType.LEFT_CHAT_MEMBER)
    dp.message.register(receive_migrate, Magic.content_type == types.ContentType.MIGRATE_TO_CHAT_ID)
    dp.message.register(receive_group_create, Magic.content_type == types.ContentType.GROUP_CHAT_CREATED)
    dp.message.register(unsupported_message_handler, Magic.content_type.in_(_UNSUPPORTED_TYPES))
    dp.message.register(topic_state_handler, Magic.content_type.in_(
        {types.ContentType.FORUM_TOPIC_CLOSED, types.ContentType.FORUM_TOPIC_REOPENED}))
    dp.inline_query.register(receive_inline)

    return dp
