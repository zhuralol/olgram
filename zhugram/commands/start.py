"""
Здесь простые команды на первом уровне вложенности: /start /help
"""

from aiogram import F, flags, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from textwrap import dedent
from zhugram.settings import ZhugramSettings
from locales.locale import _

from zhugram.router import dp


@dp.message(F.text, Command("start", ignore_case=True))
@flags.access_public
async def start(message: types.Message, state: FSMContext):
    """
    Команда /start
    """
    await state.clear()

    await message.answer(dedent(_("""
    Zhugram — это конструктор ботов обратной связи в Telegram. Подробнее \
<a href="https://github.com/zhuralol/olgram/tree/main/docs/source">читайте здесь</a>.

    Используйте эти команды, чтобы управлять этим ботом:

    /addbot - добавить бот
    /mybots - управление ботами

    /help - помощь
    """)), parse_mode="html", link_preview_options=types.LinkPreviewOptions(is_disabled=True))


@dp.message(F.text, Command("help", ignore_case=True))
@flags.access_public
async def help(message: types.Message, state: FSMContext):
    """
    Команда /help
    """
    await message.answer(dedent(_("""
    Читайте инструкции: https://github.com/zhuralol/olgram/tree/main/docs/source
    Версия {0}
    """)).format(ZhugramSettings.version()))


@dp.message(F.text, Command("chatid", ignore_case=True))
@flags.access_public
async def chat_id(message: types.Message, state: FSMContext):
    """
    Команда /chatid
    """
    await message.answer(str(message.chat.id))
