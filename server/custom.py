import logging
import typing as ty
from datetime import datetime, timedelta, timezone

from aiogram import Dispatcher, F as Magic
from aiogram import types
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.methods import SendMessage
from redis.asyncio import BlockingConnectionPool, Redis
from tortoise.expressions import F

from locales.locale import _, translators
from olgram.models.models import Bot, GroupChat, BannedUser, BotStartMessage, BotSecondMessage, MailingUser
from olgram.settings import ServerSettings
from server.errors import is_chat_not_found, is_message_error, is_unreachable
from server.inlines import inline_handler
from server.language import language_base, language_tag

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
}

# Starts a relay that the webhook answer does not wait for
Background = ty.Callable[[ty.Coroutine], None]

# A relay waits for Redis rather than fails: a message whose author was not saved cannot be answered
_REDIS_CONNECTIONS = 50
_REDIS_TIMEOUT = 60  # seconds to wait for a free connection, for a new one and for an answer

# How far the date of a message and the time of its key may be apart: Telegram and Redis may be slow
_KEY_DELAY = timedelta(minutes=10)

_redis: ty.Optional[Redis] = None


def _get_translator(message: types.Message) -> ty.Callable:
    if not message.from_user:
        return _
    return translators.get(language_base(message.from_user.language_code), _)


async def init_redis():
    global _redis
    _redis = Redis.from_pool(BlockingConnectionPool.from_url(  # close_redis() closes the pool too
        ServerSettings.redis_path(), decode_responses=True, max_connections=_REDIS_CONNECTIONS,
        timeout=_REDIS_TIMEOUT, socket_timeout=_REDIS_TIMEOUT, socket_connect_timeout=_REDIS_TIMEOUT))
    await _redis.ping()  # from_pool does not connect: fail at startup if Redis is unreachable


async def close_redis():
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


def _message_unique_id(bot_id: int, chat_id: int, message_id: int) -> str:
    return f"{bot_id}_{chat_id}_{message_id}"  # every chat numbers its messages from 1


def _old_message_unique_id(bot_id: int, message_id: int) -> str:
    return f"{bot_id}_{message_id}"


def _tag_uid(bot_id: int, user_id: int) -> str:
    return f"tag_{bot_id}_{user_id}"


def _thread_unique_id(bot_id: int, chat_id: int) -> str:
    return f"thread_{bot_id}_{chat_id}"


def _last_message_uid(bot_id: int, chat_id: int) -> str:
    return f"lm_{bot_id}_{chat_id}"


def _antiflood_marker_uid(bot_id: int, chat_id: int) -> str:
    return f"af_{bot_id}_{chat_id}"


def _edit_message_mapping(bot_id: int, orig_message: types.Message):
    return f"em_{bot_id}_{orig_message.chat.id}_{orig_message.message_id}"


def _hidden_forward_sender(message: types.Message) -> ty.Optional[str]:
    return getattr(message.forward_origin, "sender_user_name", None) or message.forward_sender_name


def _reply_to(message_id: ty.Union[int, str]) -> types.ReplyParameters:
    return types.ReplyParameters(message_id=int(message_id))


async def _answer(message: types.Message, text: str, parse_mode: ty.Optional[str] = None):
    """Unlike message.answer(), writes to the General topic if the group has topics, as aiogram 2 did"""
    await message.bot.send_message(message.chat.id, text, parse_mode=parse_mode)


async def _remember_author(bot: Bot, super_chat_id: int, sent: ty.Union[types.Message, types.MessageId],
                           message: types.Message):
    """Save who wrote the message that the bot has sent to the operators"""
    await _redis.set(_message_unique_id(bot.pk, super_chat_id, sent.message_id), message.chat.id,
                     px=ServerSettings.redis_timeout_ms())


async def _find_author(bot: Bot, sent: types.Message) -> ty.Optional[str]:
    """Who wrote the message that the bot has sent to the operators"""
    author = await _redis.get(_message_unique_id(bot.pk, sent.chat.id, sent.message_id))
    if author:
        return author

    # TODO: remove 180 days after the release of stage 1, when all these keys are gone.
    # Such a key has no chat, and the number may belong to a message in a chat that the bot used before. Then the key
    # was not written at the time of this message
    old_key = _old_message_unique_id(bot.pk, sent.message_id)
    author, time_left = await _redis.get(old_key), await _redis.pttl(old_key)
    if not author or time_left < 0:
        return None
    written_at = datetime.now(timezone.utc) - timedelta(milliseconds=ServerSettings.redis_timeout_ms() - time_left)
    return author if abs(written_at - sent.date) < _KEY_DELAY else None


async def _side_job(job: ty.Awaitable):
    """Wait for work whose failure must not stop the relay"""
    try:
        await job
    except Exception as err:
        _logger.error(f"(exception in a side job) {type(err).__name__}")


def _on_security_policy(message: types.Message, bot):
    _ = _get_translator(message)
    text = _("<b>Политика конфиденциальности</b>\n\n"
             "Этот бот не хранит ваши сообщения, имя пользователя и @username. При отправке сообщения (кроме команд "
             "/start и /security_policy) ваш идентификатор пользователя записывается в кеш и удаляется из него через "
             "180 дней после вашего последнего сообщения. Этот идентификатор используется для общения с оператором. "
             "Если оператор заблокирует вас, идентификатор останется в базе данных до разблокировки или удаления "
             "бота.\n\n")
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


async def send_user_message(message: types.Message, super_chat_id: int, bot, tag: str = ""):
    """Переслать сообщение от пользователя, добавлять к нему user info при необходимости"""
    if bot.enable_additional_info:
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
        tag = await _redis.get(_tag_uid(bot.pk, message.from_user.id))
        if tag:
            user_info += f" | tag: {tag}"

        # Добавлять информацию в конец текста
        if message.content_type == types.ContentType.TEXT \
                and len(message.text) + len(user_info) < 4093:  # noqa:E721
            new_message = await message.bot.send_message(super_chat_id, message.text + "\n\n" + user_info)
        else:  # Не добавлять информацию в конец текста, информация отдельным сообщением
            new_message = await message.bot.send_message(super_chat_id, text=user_info)
            new_message_2 = await message.copy_to(super_chat_id, reply_parameters=_reply_to(new_message.message_id))
            await _remember_author(bot, super_chat_id, new_message_2, message)
    elif tag:
        # добавлять тег в конец текста
        if message.content_type == types.ContentType.TEXT and len(message.text) + len(tag) < 4093:
            new_message = await message.bot.send_message(super_chat_id, message.text + "\n\n" + tag)
        else:
            new_message = await message.bot.send_message(super_chat_id, text=tag)
            new_message_2 = await message.copy_to(super_chat_id, reply_parameters=_reply_to(new_message.message_id))
            await _remember_author(bot, super_chat_id, new_message_2, message)
    else:
        try:
            new_message = await message.forward(super_chat_id)
        except TelegramBadRequest as err:
            if "message can't be forwarded" not in err.message.lower():
                raise
            new_message = await message.copy_to(super_chat_id)

    await _remember_author(bot, super_chat_id, new_message, message)
    return new_message


async def send_to_superchat(is_super_group: bool, message: types.Message, super_chat_id: int, bot):
    """Пересылка сообщения от пользователя оператору (логика потоков сообщений)"""
    if bot.enable_tags:
        tag = await _redis.get(_tag_uid(bot.pk, message.chat.id))
    else:
        tag = ""
    if tag:
        tag = str(tag)

    if is_super_group and bot.enable_threads:
        if bot.enable_thread_interrupt:
            thread_timeout = ServerSettings.thread_timeout_ms()
        else:
            thread_timeout = ServerSettings.redis_timeout_ms()
        thread_first_message = await _redis.get(_thread_unique_id(bot.pk, message.chat.id))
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
                        await _remember_author(bot, super_chat_id, new_message_2, message)
                else:
                    new_message = await message.copy_to(super_chat_id, reply_parameters=_reply_to(thread_first_message))
                await _remember_author(bot, super_chat_id, new_message, message)
            except TelegramBadRequest:
                new_message = await send_user_message(message, super_chat_id, bot, tag)
                await _redis.set(
                    _thread_unique_id(bot.pk, message.chat.id), new_message.message_id, px=thread_timeout)
        else:
            # переслать супер-чат
            new_message = await send_user_message(message, super_chat_id, bot, tag)
            await _redis.set(_thread_unique_id(bot.pk, message.chat.id), new_message.message_id,
                             px=ServerSettings.redis_timeout_ms())
    else:  # личные сообщения не поддерживают потоки сообщений: просто отправляем сообщение
        await send_user_message(message, super_chat_id, bot, tag)


async def _increase_count(_bot):
    _bot.incoming_messages_count = F("incoming_messages_count") + 1
    await _bot.save(update_fields=["incoming_messages_count"])


async def handle_user_message(message: types.Message, super_chat_id: int, bot):
    """Обычный пользователь прислал сообщение в бот, нужно переслать его операторам"""
    _ = _get_translator(message)
    is_super_group = super_chat_id < 0

    if bot.enable_mailing:
        await _side_job(MailingUser.get_or_create(telegram_id=message.chat.id, bot=bot))

    # Проверить, не забанен ли пользователь
    banned = await bot.banned_users.filter(telegram_id=message.chat.id)
    if banned:
        return await _answer(message, _("Вы заблокированы в этом боте"))

    # Проверить анти-флуд
    if bot.enable_antiflood:
        if await _redis.get(_antiflood_marker_uid(bot.pk, message.chat.id)):
            return await _answer(message, _("Слишком много сообщений, подождите одну минуту"))
        await _redis.setex(_antiflood_marker_uid(bot.pk, message.chat.id), 60, 1)

    # Пересылаем сообщение в супер-чат
    try:
        await send_to_superchat(is_super_group, message, super_chat_id, bot)
    except TelegramRetryAfter:
        return await _answer(message, _("Слишком много сообщений, подождите одну минуту"))
    except TelegramAPIError as err:
        if is_unreachable(err) or is_chat_not_found(err):
            return await _answer(message, _("Не удаётся связаться с владельцем бота"))
        _logger.error(f"(exception on forwarding) {err}")
        return

    await _side_job(_increase_count(bot))

    # И отправить пользователю специальный текст, если он указан и если давно не отправляли
    if bot.second_text:
        send_auto = not await _redis.get(_last_message_uid(bot.pk, message.chat.id))
        await _redis.setex(_last_message_uid(bot.pk, message.chat.id), 60 * 60 * 3, 1)
        if send_auto or bot.enable_always_second_message:
            text_obj = await BotSecondMessage.get_or_none(bot=bot, locale=language_tag(message.from_user.language_code))
            return await _answer(message, text_obj.text if text_obj else bot.second_text, parse_mode="HTML")


async def handle_operator_message(message: types.Message, super_chat_id: int, bot):
    """Оператор написал что-то, нужно переслать сообщение обратно пользователю, или забанить его и т.д."""
    _ = _get_translator(message)

    if message.reply_to_message:

        if message.reply_to_message.from_user.id != message.bot.id:
            return  # нас интересуют только ответы на сообщения бота

        # В супер-чате кто-то ответил на сообщение пользователя, нужно переслать тому пользователю
        chat_id = await _find_author(bot, message.reply_to_message)
        if not chat_id:
            channel = message.reply_to_message.forward_from_chat
            if not channel:
                return await _answer(message, _("<i>Невозможно переслать сообщение: автор не найден (сообщение слишком "
                                                "старое?)</i>"), parse_mode="HTML")
            chat_id = channel.id
        chat_id = int(chat_id)

        if message.text == "/ban":
            user, create = await BannedUser.get_or_create(telegram_id=chat_id, bot=bot)
            await user.save()
            return await _answer(message, _("Пользователь заблокирован"))

        if message.text == "/unban":
            banned_user = await bot.banned_users.filter(telegram_id=chat_id).first()
            if not banned_user:
                return await _answer(message, _("Пользователь не был забанен"))
            else:
                await banned_user.delete()
                return await _answer(message, _("Пользователь разбанен"))
        if bot.enable_tags:
            if message.text and message.text.startswith("/tag"):
                tag = message.text.replace("/tag", "")[:20].strip()
                if tag:
                    await _redis.set(_tag_uid(bot.pk, chat_id), tag, px=ServerSettings.redis_timeout_ms())
                    return await _answer(message, _("Тег выставлен"))
                else:
                    await _redis.delete(_tag_uid(bot.pk, chat_id))
                    return await _answer(message, _("Тег убран"))

        try:
            sen = await message.copy_to(chat_id)
        except TelegramAPIError as err:
            if is_message_error(err) or is_unreachable(err):
                await message.reply(_("<i>Невозможно переслать сообщение (автор заблокировал бота?)</i>"),
                                    parse_mode="HTML")
                return
            if isinstance(err, TelegramBadRequest):
                _logger.error(f"(exception on copying) {err}")
                await message.reply(_("<i>Невозможно переслать сообщение</i>"), parse_mode="HTML")
                return
            raise

        await _side_job(_redis.set(_edit_message_mapping(bot.pk, message), f"{chat_id};{sen.message_id}",
                                   px=ServerSettings.redis_timeout_ms()))

        bot.outgoing_messages_count = F("outgoing_messages_count") + 1
        await bot.save(update_fields=["outgoing_messages_count"])

    elif super_chat_id > 0:
        # в супер-чате кто-то пишет сообщение сам себе, только для личных сообщений
        if bot.enable_mailing:
            await _side_job(MailingUser.get_or_create(telegram_id=message.chat.id, bot=bot))
        await message.forward(super_chat_id)
        # И отправить пользователю специальный текст, если он указан
        if bot.second_text:
            return await _answer(message, bot.second_text, parse_mode="HTML")


async def message_handler(message: types.Message, db_bot: Bot, background: Background):
    _ = _get_translator(message)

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
        return _on_security_policy(message, db_bot)

    super_chat_id = await db_bot.super_chat_id()

    if message.chat.id != super_chat_id:
        # Это обычный чат
        background(handle_user_message(message, super_chat_id, db_bot))
    else:
        # Это супер-чат
        background(handle_operator_message(message, super_chat_id, db_bot))


async def edited_message_handler(message: types.Message, db_bot: Bot, background: Background):
    data = await _redis.get(_edit_message_mapping(db_bot.pk, message))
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
    dp.inline_query.register(receive_inline)

    return dp
