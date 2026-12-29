"""
Здесь некоторые команды администратора
"""

from aiogram import F, types
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from zhugram.models import models

from zhugram.router import dp
from zhugram.settings import ZhugramSettings
from locales.locale import _


@dp.message(F.text, Command("notifyowner", ignore_case=True))
async def notify(message: types.Message, state: FSMContext, command: CommandObject):
    """
    Команда /notify-owner
    """

    if message.chat.id != ZhugramSettings.supervisor_id():
        await message.answer(_("Недостаточно прав"))
        return

    bot_name = command.args

    if not bot_name:
        await message.answer(_("Нужно указать имя бота"))
        return

    bot = await models.Bot.filter(name=bot_name.replace("@", "")).first()

    if not bot:
        await message.answer(_("Такого бота нет в системе"))
        return

    await state.set_state("wait_owner_notify_message")
    await state.update_data({"notify_to_bot": bot.id})

    markup = types.ReplyKeyboardMarkup(keyboard=[[types.KeyboardButton(text=_("Пропустить"))]],
                                       resize_keyboard=True)

    await message.answer(_("Введите текст, который будет отправлен владельцу бота {0}. "
                           "Напишите 'Пропустить' чтобы отменить").format(bot_name), reply_markup=markup)


@dp.message(F.text, StateFilter("wait_owner_notify_message"))
async def on_notify_text(message: types.Message, state: FSMContext):
    if not message.text:
        await state.clear()
        await message.answer(_("Поддерживается только текст"), reply_markup=types.ReplyKeyboardRemove())
        return

    if message.text == _("Пропустить"):
        await state.clear()
        await message.answer(_("Отменено"), reply_markup=types.ReplyKeyboardRemove())
        return

    await state.update_data({"notify_text": message.text})
    await state.set_state("wait_owner_notify_message_confirm")

    markup = types.ReplyKeyboardMarkup(keyboard=[[types.KeyboardButton(text=_("Отправить")),
                                                  types.KeyboardButton(text=_("Отменить"))]], resize_keyboard=True)

    await message.answer("Точно отправить?", reply_markup=markup)


@dp.message(F.text, StateFilter("wait_owner_notify_message_confirm"))
async def on_notify_message_confirm(message: types.Message, state: FSMContext):
    if not message.text or (message.text != _("Отправить")):
        await state.clear()
        await message.answer(_("Отменено"), reply_markup=types.ReplyKeyboardRemove())
        return

    data = await state.get_data()
    bot = await models.Bot.get(pk=data["notify_to_bot"])
    text = data["notify_text"]
    chat_id = (await bot.owner).telegram_id

    await state.clear()
    await message.bot.send_message(chat_id, text=text)
    await message.answer(_("Отправлено"), reply_markup=types.ReplyKeyboardRemove())
