"""
Здесь работа с конкретным ботом
"""
import logging
import typing as ty

from aiogram import types
from asyncio import sleep
from datetime import datetime
from zhugram.utils.mix import send_stored_message, stored_file_id
from aiogram.exceptions import AiogramError, TelegramAPIError, TelegramRetryAfter
from aiogram import Bot as AioBot
from zhugram.models.models import Bot, BotStartMessage, BotSecondMessage
from server.errors import describe, is_person_gone, is_unreachable
from server.server import unregister_token
from locales.locale import _


async def delete_bot(bot: Bot, call: types.CallbackQuery):
    """
    Пользователь решил удалить бота
    """
    try:
        await unregister_token(bot.decrypted_token())
    except TelegramAPIError as err:
        # Вероятно пользователь сбросил токен или удалил бот, это уже не наши проблемы
        if not is_unreachable(err):
            raise
    await bot.delete()
    await call.answer(_("Бот удалён"))
    try:
        await call.bot.delete_message(call.message.chat.id, call.message.message_id)
    except TelegramAPIError:
        pass


async def reset_bot_text(bot: Bot, call: types.CallbackQuery, state):
    """
    Пользователь решил сбросить текст бота к default
    :param bot:
    :param call:
    :return:
    """
    lang = (await state.get_data()).get("lang", "none")
    if lang == "none":
        await BotStartMessage.filter(bot=bot).delete()
        bot.start_text = bot._meta.fields_map['start_text'].default
        await bot.save(update_fields=["start_text"])
    else:
        await BotStartMessage.filter(bot=bot, locale=lang).delete()
    await call.answer(_("Текст сброшен"))


async def reset_bot_second_text(bot: Bot, call: types.CallbackQuery, state):
    """
    Пользователь решил сбросить second text бота
    :param bot:
    :param call:
    :return:
    """
    lang = (await state.get_data()).get("lang", "none")
    if lang == "none":
        await BotSecondMessage.filter(bot=bot).delete()
        bot.second_text = bot._meta.fields_map['second_text'].default
        await bot.save(update_fields=["second_text"])
    else:
        await BotSecondMessage.filter(bot=bot, locale=lang).delete()
    await call.answer(_("Текст сброшен"))


async def select_chat(bot: Bot, call: types.CallbackQuery, chat: str):
    """
    Пользователь выбрал чат, в который хочет получать сообщения от бота
    :param bot:
    :param call:
    :param chat:
    :return:
    """
    if chat == "personal":
        bot.group_chat = None
        await bot.save(update_fields=["group_chat_id"])
        await call.answer(_("Выбран личный чат"))
        return
    if chat == "leave":
        bot.group_chat = None
        await bot.save(update_fields=["group_chat_id"])
        chats = await bot.group_chats.all()
        async with AioBot(bot.decrypted_token()) as a_bot:
            for chat in chats:
                try:
                    await bot.group_chats.remove(chat)  # сам чат не удаляем: он общий для всех ботов
                    await a_bot.leave_chat(chat.chat_id)
                except TelegramAPIError:
                    pass
        await call.answer(_("Бот вышел из чатов"))
        return

    chat_obj = await bot.group_chats.filter(id=chat).first()
    if not chat_obj:
        await call.answer(_("Нельзя привязать бота к этому чату"))
        return
    bot.group_chat = chat_obj
    await bot.save(update_fields=["group_chat_id"])
    await call.answer(_("Выбран чат {0}").format(chat_obj.name))


async def threads(bot: Bot, call: types.CallbackQuery):
    bot.enable_threads = not bot.enable_threads
    await bot.save(update_fields=["enable_threads"])


async def additional_info(bot: Bot, call: types.CallbackQuery):
    bot.enable_additional_info = not bot.enable_additional_info
    await bot.save(update_fields=["enable_additional_info"])


async def always_second_message(bot: Bot, call: types.CallbackQuery):
    bot.enable_always_second_message = not bot.enable_always_second_message
    await bot.save(update_fields=["enable_always_second_message"])


async def thread_interrupt(bot: Bot, call: types.CallbackQuery):
    bot.enable_thread_interrupt = not bot.enable_thread_interrupt
    await bot.save(update_fields=["enable_thread_interrupt"])


async def olgram_text(bot: Bot, call: types.CallbackQuery):
    if await bot.is_promo():
        bot.enable_olgram_text = not bot.enable_olgram_text
        await bot.save(update_fields=["enable_olgram_text"])


async def antiflood(bot: Bot, call: types.CallbackQuery):
    bot.enable_antiflood = not bot.enable_antiflood
    await bot.save(update_fields=["enable_antiflood"])


async def mailing(bot: Bot, call: types.CallbackQuery):
    bot.enable_mailing = not bot.enable_mailing
    await bot.save(update_fields=["enable_mailing"])


async def tags(bot: Bot, call: types.CallbackQuery):
    bot.enable_tags = not bot.enable_tags
    await bot.save(update_fields=["enable_tags"])


async def topics_problem(bot: Bot) -> ty.Optional[str]:
    """Что мешает включить темы"""
    group = await bot.group_chat
    if not group:
        return _("Сначала привяжите бота к группе: меню бота → Чат")
    try:
        async with AioBot(bot.decrypted_token()) as a_bot:
            chat = await a_bot.get_chat(group.chat_id)
            member = await a_bot.get_chat_member(group.chat_id, a_bot.id)
    except AiogramError as err:
        logging.error("Failed to check the group of bot %s: %s", bot.id, describe(err))
        return _("Бот не видит эту группу. Добавьте его в группу ещё раз")
    if not chat.is_forum:
        return _("Включите темы в настройках группы и попробуйте ещё раз")
    if not getattr(member, "can_manage_topics", False):
        return _("Сделайте бота администратором группы с правом управлять темами")
    return None


async def topics(bot: Bot, call: types.CallbackQuery) -> bool:
    """Включить или выключить темы. False - не получилось, пользователь уже знает почему"""
    if not bot.enable_topics:
        problem = await topics_problem(bot)
        if problem:
            await call.answer(problem, show_alert=True)
            return False
    bot.enable_topics = not bot.enable_topics
    await bot.save(update_fields=["enable_topics"])
    return True


async def go_mailing(bot: Bot, context: dict) -> int:
    users = await bot.mailing_users

    count = 0

    async with AioBot(bot.decrypted_token()) as a_bot:
        for user in users:
            bot.last_mailing_at = datetime.now()
            await bot.save(update_fields=["last_mailing_at"])
            try:
                await sleep(0.05)
                try:
                    message = await send_stored_message(context, a_bot, user.telegram_id)
                except TelegramRetryAfter as err:
                    await sleep(err.retry_after)
                    message = await send_stored_message(context, a_bot, user.telegram_id)

                # Telegram может изменить тип файла, и тогда отправить его по идентификатору не получится
                if getattr(message, context["mailing_content_type"]):
                    context["mailing_id"] = stored_file_id(message)
                    if context["mailing_id"]:
                        context.pop("mailing_data", None)  # больше не нужен, а рассылка может быть долгой
                count += 1
            except Exception as err:
                if isinstance(err, TelegramAPIError) and is_person_gone(err):
                    await user.delete()
                else:
                    logging.error("mailing error: %s", describe(err))

    return count
