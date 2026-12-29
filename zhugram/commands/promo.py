"""
Здесь промокоды
"""


from aiogram import F, types
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from zhugram.models import models
from uuid import UUID

from zhugram.router import dp
from zhugram.settings import ZhugramSettings
from locales.locale import _


@dp.message(F.text, Command("newpromo", ignore_case=True))
async def new_promo(message: types.Message, state: FSMContext):
    """
    Команда /newpromo
    """

    if message.chat.id != ZhugramSettings.supervisor_id():
        await message.answer(_("Недостаточно прав"))
        return

    promo = await models.Promo()
    await message.answer(_("```{0}```").format(promo.code), parse_mode="Markdown")

    await promo.save()


@dp.message(F.text, Command("delpromo", ignore_case=True))
async def del_promo(message: types.Message, state: FSMContext, command: CommandObject):
    """
    Команда /delpromo
    """

    if message.chat.id != ZhugramSettings.supervisor_id():
        await message.answer(_("Недостаточно прав"))
        return

    try:
        uuid = UUID((command.args or "").strip())
        promo = await models.Promo.get_or_none(code=uuid)
    except ValueError:
        return await message.answer(_("Неправильный токен"))

    if not promo:
        return await message.answer(_("Такого кода не существует"))

    if promo.owner_id:
        await models.Bot.filter(owner_id=promo.owner_id).update(enable_olgram_text=True)

    await promo.delete()

    await message.answer(_("Промокод отозван"))


@dp.message(F.text, Command("setpromo", ignore_case=True))
async def setpromo(message: types.Message, state: FSMContext, command: CommandObject):
    """
    Команда /setpromo
    """

    arg = command.args
    if not arg:
        return await message.answer(_("Укажите аргумент: промокод. Например: <pre>/setpromo my-promo-code</pre>"),
                                    parse_mode="HTML")

    arg = arg.strip()

    try:
        UUID(arg)
    except ValueError:
        return await message.answer(_("Промокод не найден"))

    promo = await models.Promo.get_or_none(code=arg)
    if not promo:
        return await message.answer(_("Промокод не найден"))

    if promo.owner:
        return await message.answer(_("Промокод уже использован"))

    user, created = await models.User.get_or_create(telegram_id=message.from_user.id)
    promo.owner = user
    await promo.save(update_fields=["owner_id"])

    await message.answer(_("Промокод активирован! Спасибо 🙌"))
