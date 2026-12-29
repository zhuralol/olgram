"""
Здесь работа с ботами на первом уровне вложенности: список ботов, добавление ботов
"""
from aiogram import F, types, Bot as AioBot
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.utils.token import TokenValidationError
from tortoise.exceptions import IntegrityError
import re
from textwrap import dedent

from zhugram.models.models import Bot, User
from zhugram.settings import ZhugramSettings, BotSettings
from zhugram.commands.menu import TEXT_BUT_NOT_COMMAND, send_bots_menu
from server.errors import describe, is_unreachable
from server.server import register_token, unregister_token
from locales.locale import _

from zhugram.router import dp

import logging

logger = logging.getLogger(__name__)


ANONYMOUS = F.sender_chat  # анонимный администратор группы или канал: у них всех один и тот же from_user


@dp.message(F.text, ANONYMOUS, Command("mybots", "addbot", ignore_case=True))
async def anonymous_admin(message: types.Message):
    """
    Владельца ботов нужно отличать от других людей
    """
    await message.answer(_("Напишите мне в личные сообщения: анонимные администраторы для меня неразличимы"))


token_pattern = r'[0-9]{8,10}:[a-zA-Z0-9_-]{35}'


@dp.message(F.text, Command("mybots", ignore_case=True))
async def my_bots(message: types.Message, state: FSMContext):
    """
    Команда /mybots (список ботов)
    """
    return await send_bots_menu(message.chat.id, message.from_user.id)


@dp.message(F.text, Command("addbot", ignore_case=True))
async def add_bot(message: types.Message, state: FSMContext):
    """
    Команда /addbot (добавить бота)
    """
    user = await User.get_or_none(telegram_id=message.from_user.id)
    max_bot_count = ZhugramSettings.max_bots_per_user()
    if user and await user.is_promo():
        max_bot_count = ZhugramSettings.max_bots_per_user_promo()
    bot_count = await Bot.filter(owner__telegram_id=message.from_user.id).count()
    if bot_count >= max_bot_count:
        await message.answer(_("У вас уже слишком много ботов. Удалите какой-нибудь свой бот из Zhugram"
                               "(/mybots -> (Выбрать бота) -> Удалить бот)"))
        return

    await message.answer(dedent(_("""
    Чтобы подключить бот, вам нужно выполнить три действия:

    1. Перейдите в бот @BotFather, нажмите START и отправьте команду /newbot
    2. Введите название бота, а потом username бота.
    3. После создания бота перешлите ответное сообщение в этот бот или скопируйте и пришлите token бота.

    Важно: не подключайте боты, которые используются в других сервисах (Manybot, Chatfuel, Livegram и других).
    """)))
    await state.set_state("add_bot")


@dp.message(StateFilter("add_bot"), ~ANONYMOUS, TEXT_BUT_NOT_COMMAND)
async def bot_added(message: types.Message, state: FSMContext):
    """
    Пользователь добавляет бота и мы ждём от него токен
    """
    token = re.findall(token_pattern, message.text)

    async def on_invalid_token():
        await message.answer(dedent(_("""
        Это не токен бота.

        Токен выглядит вот так: 123456789:AAAA-abc123_AbcdEFghijKLMnopqrstu12
        """)))

    async def on_dummy_token():
        await message.answer(dedent(_("""
        Не удалось запустить этого бота: неверный токен
        """)))

    async def on_unknown_error():
        await message.answer(dedent(_("""
        Не удалось запустить этого бота: непредвиденная ошибка
        """)))

    async def on_duplication_bot():
        await message.answer(dedent(_("""
        Такой бот уже есть в базе данных
        """)))

    async def on_connection_error():
        await message.answer(_("Не удалось подключить бота к серверу. Попробуйте прислать токен ещё раз через минуту. "
                               "Если не поможет, напишите администратору Zhugram: возможно, Telegram не принимает "
                               "адрес сервера"))

    if not token:
        return await on_invalid_token()

    token = token[0]

    try:
        async with AioBot(token) as test_bot:
            test_bot_info = await test_bot.get_me()
    except TokenValidationError:
        return await on_invalid_token()
    except TelegramAPIError as err:
        if is_unreachable(err):
            return await on_dummy_token()
        return await on_unknown_error()

    if token == BotSettings.token():
        return await on_duplication_bot()

    user, created = await User.get_or_create(telegram_id=message.from_user.id)
    bot = Bot(token=Bot.encrypted_token(token), owner=user, name=test_bot_info.username,
              super_chat_id=message.from_user.id)
    try:
        await bot.save()
    except IntegrityError:
        return await on_duplication_bot()

    try:
        is_registered = await register_token(bot)
    except TelegramAPIError as err:
        logger.error("Failed to connect bot %s: %s", bot.id, describe(err))
        is_registered = False
    if not is_registered:
        await bot.delete()
        try:
            await unregister_token(token)  # вебхук мог успеть установиться
        except TelegramAPIError:
            pass
        return await on_connection_error()

    await message.answer(_("Бот добавлен! Список ваших ботов: /mybots"))
    await state.clear()
