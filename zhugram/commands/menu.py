import logging
import re
from collections import Counter
from io import BytesIO
from zhugram.router import bot as zhugram_bot, dp
from datetime import datetime, timedelta, timezone
from aiogram import F, types
from zhugram.models.models import Bot, User, DefaultAnswer, BotStartMessage, BotSecondMessage
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from textwrap import dedent
from zhugram.utils.callback import MenuCallback, menu_data
from zhugram.utils.keyboard import Keyboard
from zhugram.utils.mix import edit_or_create, button_text_limit, wrap, send_stored_message
from zhugram.commands import bot_actions
from server.errors import describe
from locales.locale import _

import typing as ty


empty = "0"


def _matches(pattern: str):
    """Фильтр: выражение ищется в каждой строке текста"""
    return F.text.regexp(re.compile(pattern, re.IGNORECASE | re.MULTILINE), mode="search")


TEXT_BUT_NOT_COMMAND = _matches("^[^/].+")


MAX_CHATS_IN_MENU = 50  # Telegram не принимает больше 100 кнопок, а добавить бота в свой чат может кто угодно


async def _get_own_bot(message: types.Message, state: FSMContext) -> ty.Optional[Bot]:
    """
    Бот, о котором идёт диалог. Если у него уже другой владелец или его удалили, диалог завершается
    """
    bot = await Bot.get_or_none(id=(await state.get_data()).get("bot_id"), owner__telegram_id=message.from_user.id)
    if not bot:
        await state.clear()
        await message.answer(_("У вас нет прав на этого бота"))
    return bot


async def send_bots_menu(chat_id: int, user_id: int, call=None):
    """
    Отправить пользователю список ботов
    :return:
    """
    if call:
        await call.answer()

    user = await User.get_or_none(telegram_id=user_id)
    bots = await Bot.filter(owner=user)
    if not bots:
        await zhugram_bot.send_message(chat_id, dedent(_("""
        У вас нет добавленных ботов.

        Отправьте команду /addbot, чтобы добавить бот.
        """)))
        return

    keyboard = Keyboard(row_width=2)
    for bot in bots:
        keyboard.insert(
            types.InlineKeyboardButton(text="@" + bot.name,
                                       callback_data=menu_data(level=1, bot_id=bot.id, operation=empty,
                                                               chat=empty))
        )

    text = _("Ваши боты")
    if call:
        await edit_or_create(call, text, keyboard.markup())
    else:
        await zhugram_bot.send_message(chat_id, text, reply_markup=keyboard.markup())


async def send_chats_menu(bot: Bot, call: types.CallbackQuery):
    await call.answer()
    keyboard = Keyboard(row_width=2)

    chats = await bot.group_chats.all().order_by("-id")
    chats.sort(key=lambda chat: chat.id != bot.group_chat_id)  # выбранный чат первый, потом самые новые
    chats = chats[:MAX_CHATS_IN_MENU]
    names = Counter(chat.name.strip().casefold() for chat in chats)

    for chat in chats:
        text = button_text_limit(chat.name)
        if names[chat.name.strip().casefold()] > 1:  # кто-то мог назвать свой чат так же, как чат операторов
            text += f" ({chat.chat_id})"
        keyboard.insert(
            types.InlineKeyboardButton(text=text,
                                       callback_data=menu_data(level=3, bot_id=bot.id, operation="chat",
                                                               chat=chat.id))
        )
    if chats:
        keyboard.insert(
            types.InlineKeyboardButton(text=_("Личные сообщения"),
                                       callback_data=menu_data(level=3, bot_id=bot.id, operation="chat",
                                                               chat="personal"))
        )
        keyboard.insert(
            types.InlineKeyboardButton(text=_("❗️ Выйти из всех чатов"),
                                       callback_data=menu_data(level=3, bot_id=bot.id, operation="chat",
                                                               chat="leave"))
        )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("<< Назад"),
                                   callback_data=menu_data(level=1, bot_id=bot.id, operation=empty,
                                                           chat=empty))
    )

    if not chats:
        text = dedent(_("""
        Этот бот не добавлен в чаты, поэтому все сообщения будут приходить вам в бот.
        Чтобы подключить чат — добавьте бот @{0} в чат, откройте это меню ещё раз и выберите добавленный чат.
        Если ваш бот состоял в групповом чате до того, как его добавили в Zhugram - удалите бота из чата и добавьте
        снова.
        """)).format(bot.name)
    else:
        text = dedent(_("""
        В этом разделе вы можете привязать бота @{0} к чату.
        Выберите чат, куда бот будет пересылать сообщения.
        """)).format(bot.name)

    await edit_or_create(call, text, keyboard.markup())


async def send_bot_menu(bot: Bot, call: types.CallbackQuery):
    await call.answer()
    keyboard = Keyboard(row_width=2)
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Текст"),
                                   callback_data=menu_data(level=2, bot_id=bot.id, operation="text",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Чат"),
                                   callback_data=menu_data(level=2, bot_id=bot.id, operation="chat",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Удалить бот"),
                                   callback_data=menu_data(level=2, bot_id=bot.id, operation="delete",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Статистика"),
                                   callback_data=menu_data(level=2, bot_id=bot.id, operation="stat",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("<< Назад"),
                                   callback_data=menu_data(level=0, bot_id=empty, operation=empty, chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Опции"),
                                   callback_data=menu_data(level=2, bot_id=bot.id, operation="settings",
                                                           chat=empty))
    )
    if bot.enable_mailing:
        keyboard.insert(
            types.InlineKeyboardButton(text=_("Рассылка"),
                                       callback_data=menu_data(level=2, bot_id=bot.id, operation="go_mailing",
                                                               chat=empty))
        )

    await edit_or_create(call, dedent(_("""
    Управление ботом @{0}.

    Если у вас возникли вопросы по настройке бота, то посмотрите нашу справку /help
    """)).format(bot.name), reply_markup=keyboard.markup())


async def send_bot_delete_menu(bot: Bot, call: types.CallbackQuery):
    await call.answer()
    keyboard = Keyboard(row_width=2)
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Да, удалить бот"),
                                   callback_data=menu_data(level=3, bot_id=bot.id, operation="delete_yes",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("<< Назад"),
                                   callback_data=menu_data(level=1, bot_id=bot.id, operation=empty, chat=empty))
    )

    await edit_or_create(call, dedent(_("""
    Вы уверены, что хотите удалить бота @{0}?
    """)).format(bot.name), reply_markup=keyboard.markup())


async def send_bot_settings_menu(bot: Bot, call: types.CallbackQuery):
    await call.answer()
    keyboard = Keyboard(row_width=2)
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Потоки сообщений"),
                                   callback_data=menu_data(level=3, bot_id=bot.id, operation="threads",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Данные пользователя"),
                                   callback_data=menu_data(level=3, bot_id=bot.id, operation="additional_info",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Антифлуд"),
                                   callback_data=menu_data(level=3, bot_id=bot.id, operation="antiflood",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Автоответчик всегда"),
                                   callback_data=menu_data(level=3, bot_id=bot.id,
                                                           operation="always_second_message",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Рассылка"),
                                   callback_data=menu_data(level=3, bot_id=bot.id, operation="mailing",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Прерывать поток"),
                                   callback_data=menu_data(level=3, bot_id=bot.id,
                                                           operation="thread_interrupt",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Теги"),
                                   callback_data=menu_data(level=3, bot_id=bot.id,
                                                           operation="tags",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Темы"),
                                   callback_data=menu_data(level=3, bot_id=bot.id, operation="topics",
                                                           chat=empty))
    )
    is_promo = await bot.is_promo()
    if is_promo:
        keyboard.insert(
            types.InlineKeyboardButton(text=_("Zhugram подпись"),
                                       callback_data=menu_data(level=3, bot_id=bot.id, operation="olgram_text",
                                                               chat=empty))
        )

    keyboard.insert(
        types.InlineKeyboardButton(text=_("<< Назад"),
                                   callback_data=menu_data(level=1, bot_id=bot.id, operation=empty,
                                                           chat=empty))
    )

    thread_turn = _("включены") if bot.enable_threads else _("выключены")
    info_turn = _("включены") if bot.enable_additional_info else _("выключены")
    antiflood_turn = _("включен") if bot.enable_antiflood else _("выключен")
    enable_always_second_message = _("включён") if bot.enable_always_second_message else _("выключен")
    thread_interrupt = _("да") if bot.enable_thread_interrupt else _("нет")
    mailing_turn = _("включена") if bot.enable_mailing else _("выключена")
    tags_turn = _("включены") if bot.enable_tags else _("выключены")
    text = dedent(_("""
    <a href="https://github.com/zhuralol/olgram/blob/main/docs/source/options.rst#threads">Потоки сообщений</a>: <b>{0}</b>
    <a href="https://github.com/zhuralol/olgram/blob/main/docs/source/options.rst#user-info">Данные пользователя</a>: <b>{1}</b>
    <a href="https://github.com/zhuralol/olgram/blob/main/docs/source/options.rst#antiflood">Антифлуд</a>: <b>{2}</b>
    <a href="https://github.com/zhuralol/olgram/blob/main/docs/source/options.rst#always_second_message">Автоответчик всегда</a>: <b>{3}</b>
    <a href="https://github.com/zhuralol/olgram/blob/main/docs/source/options.rst#thread_interrupt">Прерывать поток</a>: <b>{4}</b>
    <a href="https://github.com/zhuralol/olgram/blob/main/docs/source/options.rst#mailing">Рассылка</a>: <b>{5}</b>
    Теги: <b>{6}</b>
    """)).format(thread_turn, info_turn, antiflood_turn, enable_always_second_message, thread_interrupt,  # noqa: E501
                 mailing_turn, tags_turn)
    text += _("Темы: <b>{0}</b>").format(_("включены") if bot.enable_topics else _("выключены")) + "\n"

    if is_promo:
        zhugram_turn = _("включена") if bot.enable_olgram_text else _("выключена")
        text += _("Zhugram подпись: <b>{0}</b>").format(zhugram_turn)

    await edit_or_create(call, text, reply_markup=keyboard.markup(), parse_mode="HTML")


languages = {
    "en": "English 🇺🇸",
    "ru": "Русский 🇷🇺",
    "uk": "Український 🇺🇦",
    "tr": "Türkçe 🇹🇷",
    "hy": "հայերեն 🇦🇲",
    "ka": "ქართული ენა 🇬🇪"
}


async def send_bot_text_menu(bot: Bot, call: ty.Optional[types.CallbackQuery] = None, chat_id: ty.Optional[int] = None,
                             state=None):
    if call:
        await call.answer()

    lang = (await state.get_data()).get("lang", "none")

    prepared_languages = {ln.locale: ln.text for ln in await bot.start_texts}

    keyboard = Keyboard(row_width=2)
    keyboard.insert(
        types.InlineKeyboardButton(text=_("<< Завершить редактирование"),
                                   callback_data=menu_data(level=1, bot_id=bot.id, operation=empty, chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Автоответчик"),
                                   callback_data=menu_data(level=3, bot_id=bot.id, operation="next_text",
                                                           chat=empty))
    )
    keyboard.row(
        types.InlineKeyboardButton(text=_("Сбросить текст"),
                                   callback_data=menu_data(level=3, bot_id=bot.id, operation="reset_text",
                                                           chat=empty))
    )
    keyboard.add(
        types.InlineKeyboardButton(text=("🟢 " if lang == "none" else "") + _("[все языки]"),
                                   callback_data=menu_data(level=3, bot_id=bot.id,
                                                           operation="slang_none", chat=empty))
    )
    for code, name in languages.items():
        prefix = ""
        if code == lang:
            prefix = "🟢 "
        elif code in prepared_languages:
            prefix = "✔️ "
        keyboard.insert(
            types.InlineKeyboardButton(text=prefix + name,
                                       callback_data=menu_data(level=3, bot_id=bot.id,
                                                               operation=f"slang_{code}",
                                                               chat=empty))
        )

    text = dedent(_("""
    Сейчас вы редактируете текст, который отправляется после того, как пользователь отправит вашему боту @{0}
    команду /start

    Текущий текст{2}:
    <pre>{1}</pre>
    Отправьте сообщение, чтобы изменить текст.
    """))
    text = text.format(bot.name,
                       prepared_languages.get(lang, bot.start_text),
                       _(" (для языка {0})").format(languages[lang]) if lang != "none" else "")
    if call:
        await edit_or_create(call, text, keyboard.markup(), parse_mode="HTML")
    else:
        await zhugram_bot.send_message(chat_id, text, reply_markup=keyboard.markup(), parse_mode="HTML")


async def send_bot_mailing_menu(bot: Bot, call: ty.Optional[types.CallbackQuery] = None,
                                chat_id: ty.Optional[int] = None):
    if call:
        await call.answer()
    keyboard = Keyboard(row_width=1)
    keyboard.insert(
        types.InlineKeyboardButton(text=_("<< Отменить рассылку"),
                                   callback_data=menu_data(level=1, bot_id=bot.id, operation=empty, chat=empty))
    )

    text = dedent(_("""
    Напишите сообщение, которое нужно разослать всем подписчикам вашего бота @{0}. 
    У сообщения будет до {1} получателей. 
    Учтите, что
    1. Рассылается только одно сообщение за раз (в т.ч. только одна картинка)
    2. Когда рассылка запущена, её нельзя отменить 
    """))  # noqa: W291
    text = text.format(bot.name, len(await bot.mailing_users))
    if call:
        await edit_or_create(call, text, keyboard.markup(), parse_mode="HTML")
    else:
        await zhugram_bot.send_message(chat_id, text, reply_markup=keyboard.markup(), parse_mode="HTML")


async def _download(file_id: str) -> ty.Optional[bytes]:
    buffer = BytesIO()
    try:
        await zhugram_bot.download(file_id, buffer, timeout=5)
    except Exception as err:
        logging.error("Error downloading file: %s", describe(err))
        return None
    return buffer.getvalue()


@dp.message(StateFilter("wait_mailing_text"),
            F.content_type.in_({types.ContentType.TEXT,
                                types.ContentType.LOCATION,
                                types.ContentType.DOCUMENT,
                                types.ContentType.PHOTO,
                                types.ContentType.LIVE_PHOTO,
                                types.ContentType.AUDIO,
                                types.ContentType.VIDEO}))  # TODO: not command
async def mailing_text_received(message: types.Message, state: FSMContext):
    bot = await _get_own_bot(message, state)
    if not bot:
        return
    content_type = message.content_type
    if content_type == types.ContentType.LIVE_PHOTO:
        content_type = types.ContentType.PHOTO  # в таком сообщении есть и обычная фотография, рассылается она

    # Файл мог остаться от предыдущего сообщения
    mailing_data = {"mailing_content_type": content_type, "mailing_zhugram_file_id": None}
    content = None

    if content_type == types.ContentType.TEXT:
        mailing_data["mailing_text"] = message.html_text
    elif content_type == types.ContentType.LOCATION:
        mailing_data["mailing_location"] = {"latitude": message.location.latitude,
                                            "longitude": message.location.longitude}
    else:
        mailing_data["mailing_caption"] = message.caption

        if content_type == types.ContentType.PHOTO:
            obj = message.photo[-1]
        elif content_type == types.ContentType.DOCUMENT:
            obj = message.document
        elif content_type == types.ContentType.AUDIO:
            obj = message.audio
        else:
            obj = message.video
        if obj.file_size and obj.file_size > 4194304:
            return await message.answer(_("Слишком большой файл (4 Мб максимум)"))

        mailing_data["mailing_zhugram_file_id"] = obj.file_id
        mailing_data["mailing_file_name"] = getattr(obj, "file_name", None)
        content = await _download(obj.file_id)
        if content is None:
            return await message.answer(_("Не удалось загрузить файл (слишком большой размер?)"))
    # Сам файл в диалоге не хранится: диалоги живут в памяти, и завершать их никто не обязан
    preview = await send_stored_message({**mailing_data, "mailing_data": content}, zhugram_bot, message.chat.id)
    await state.update_data(mailing_data)

    keyboard = Keyboard(row_width=1)
    keyboard.insert(
        types.InlineKeyboardButton(text=_("<< Отменить рассылку"),
                                   callback_data=menu_data(level=1, bot_id=bot.id, operation=empty, chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Да, начать рассылку"),
                                   callback_data=menu_data(level=3, bot_id=bot.id, operation="go_go_mailing",
                                                           chat=empty))
    )

    await zhugram_bot.send_message(message.chat.id,
                                   reply_parameters=types.ReplyParameters(message_id=preview.message_id),
                                   text="Вы уверены, что хотите разослать это сообщение всем пользователям?",
                                   reply_markup=keyboard.markup())


async def send_bot_statistic_menu(bot: Bot, call: ty.Optional[types.CallbackQuery] = None,
                                  chat_id: ty.Optional[int] = None):
    if call:
        await call.answer()
    keyboard = Keyboard(row_width=2)
    keyboard.insert(
        types.InlineKeyboardButton(text=_("<< Назад"),
                                   callback_data=menu_data(level=1, bot_id=bot.id, operation=empty, chat=empty))
    )

    text = dedent(_("""
    Статистика по боту @{0}

    Входящих сообщений: <b>{1}</b>
    Ответных сообщений: <b>{2}</b>
    Шаблоны ответов: <b>{3}</b>
    Забанено пользователей: <b>{4}</b>
    """)).format(bot.name, bot.incoming_messages_count, bot.outgoing_messages_count, len(await bot.answers),
                 len(await bot.banned_users))
    if call:
        await edit_or_create(call, text, keyboard.markup(), parse_mode="HTML")
    else:
        await zhugram_bot.send_message(chat_id, text, reply_markup=keyboard.markup(), parse_mode="HTML")


async def send_bot_second_text_menu(bot: Bot, call: ty.Optional[types.CallbackQuery] = None,
                                    chat_id: ty.Optional[int] = None, state=None):
    if call:
        await call.answer()

    lang = (await state.get_data()).get("lang", "none")

    prepared_languages = {ln.locale: ln.text for ln in await bot.second_texts}

    keyboard = Keyboard(row_width=2)
    keyboard.insert(
        types.InlineKeyboardButton(text=_("<< Завершить редактирование"),
                                   callback_data=menu_data(level=1, bot_id=bot.id, operation=empty, chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Предыдущий текст"),
                                   callback_data=menu_data(level=2, bot_id=bot.id, operation="text",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Шаблоны ответов..."),
                                   callback_data=menu_data(level=3, bot_id=bot.id, operation="templates",
                                                           chat=empty))
    )
    keyboard.insert(
        types.InlineKeyboardButton(text=_("Сбросить текст"),
                                   callback_data=menu_data(level=3, bot_id=bot.id,
                                                           operation="reset_second_text", chat=empty))
    )
    keyboard.add(
        types.InlineKeyboardButton(text=("🟢 " if lang == "none" else "") + _("[все языки]"),
                                   callback_data=menu_data(level=3, bot_id=bot.id,
                                                           operation="alang_none", chat=empty))
    )
    for code, name in languages.items():
        prefix = ""
        if code == lang:
            prefix = "🟢 "
        elif code in prepared_languages:
            prefix = "✔️ "
        keyboard.insert(
            types.InlineKeyboardButton(text=prefix + name,
                                       callback_data=menu_data(level=3, bot_id=bot.id,
                                                               operation=f"alang_{code}",
                                                               chat=empty))
        )

    text = dedent(_("""
    Сейчас вы редактируете текст автоответчика. Это сообщение отправляется в ответ на все входящие сообщения @{0} \
автоматически. По умолчанию оно отключено.

    Текущий текст{2}:
    <pre>{1}</pre>
    Отправьте сообщение, чтобы изменить текст.
    """))
    text = text.format(bot.name,
                       prepared_languages.get(lang, bot.second_text or _("отключено")),
                       _(" (для языка {0})").format(languages[lang]) if lang != "none" else "")
    if call:
        await edit_or_create(call, text, keyboard.markup(), parse_mode="HTML")
    else:
        await zhugram_bot.send_message(chat_id, text, reply_markup=keyboard.markup(), parse_mode="HTML")


async def send_bot_templates_menu(bot: Bot, call: ty.Optional[types.CallbackQuery] = None,
                                  chat_id: ty.Optional[int] = None):
    if call:
        await call.answer()
    keyboard = Keyboard(row_width=2)
    keyboard.insert(
        types.InlineKeyboardButton(text=_("<< Завершить редактирование"),
                                   callback_data=menu_data(level=1, bot_id=bot.id, operation=empty, chat=empty))
    )

    text = dedent(_("""
    Сейчас вы редактируете шаблоны ответов для @{0}. Текущие шаблоны:

    <pre>
    {1}
    </pre>
    Отправьте какую-нибудь фразу (например: "Ваш заказ готов, ожидайте!"), чтобы добавить её в шаблон.
    Чтобы удалить шаблон из списка, отправьте его номер в списке (например, 4)
    """))

    templates = await bot.answers

    total_text_len = sum(len(t.text) for t in templates) + len(text)  # примерная длина текста
    max_len = 1000
    if total_text_len > 4000:
        max_len = 100

    templates_text = "\n".join(f"{n}. {wrap(template.text, max_len)}" for n, template in enumerate(templates))
    if not templates_text:
        templates_text = _("(нет шаблонов)")
    text = text.format(bot.name, templates_text)
    if call:
        await edit_or_create(call, text, keyboard.markup(), parse_mode="HTML")
    else:
        await zhugram_bot.send_message(chat_id, text, reply_markup=keyboard.markup(), parse_mode="HTML")


@dp.message(StateFilter("wait_start_text"), TEXT_BUT_NOT_COMMAND)
async def start_text_received(message: types.Message, state: FSMContext):
    bot = await _get_own_bot(message, state)
    if not bot:
        return
    lang = (await state.get_data()).get("lang", "none")

    if lang == "none":
        bot.start_text = message.html_text
        await bot.save(update_fields=["start_text"])
    else:
        obj, created = await BotStartMessage.get_or_create(bot=bot,
                                                           locale=lang,
                                                           defaults={"text": message.html_text})
        if not created:
            obj.text = message.html_text
            await obj.save(update_fields=["text"])
    await send_bot_text_menu(bot, chat_id=message.chat.id, state=state)


@dp.message(StateFilter("wait_second_text"), TEXT_BUT_NOT_COMMAND)
async def second_text_received(message: types.Message, state: FSMContext):
    bot = await _get_own_bot(message, state)
    if not bot:
        return
    lang = (await state.get_data()).get("lang", "none")

    if lang == "none":
        bot.second_text = message.html_text
        await bot.save(update_fields=["second_text"])
    else:
        obj, created = await BotSecondMessage.get_or_create(bot=bot,
                                                            locale=lang,
                                                            defaults={"text": message.html_text})
        if not created:
            obj.text = message.html_text
            await obj.save(update_fields=["text"])
        if not bot.second_text:
            bot.second_text = message.html_text
            await bot.save(update_fields=["second_text"])
    await send_bot_second_text_menu(bot, chat_id=message.chat.id, state=state)


@dp.message(StateFilter("wait_template"), _matches("^[^/](.+)?"))  # Not command
async def template_received(message: types.Message, state: FSMContext):
    bot = await _get_own_bot(message, state)
    if not bot:
        return

    if message.text.isdigit():
        # Delete template
        number = int(message.text)
        templates = await bot.answers
        if not templates:
            await message.answer(_("У вас нет шаблонов, чтобы их удалять"))
        if number < 0 or number >= len(templates):
            await message.answer(_("Неправильное число. Чтобы удалить шаблон, введите число от 0 до {0}").format(
                len(templates)))
            return
        await templates[number].delete()
    else:
        # Add template
        total_templates = len(await bot.answers)
        if total_templates > 30:
            await message.answer(_("У вашего бота уже слишком много шаблонов"))
        else:
            answers = await bot.answers.filter(text=message.text)
            if answers:
                await message.answer(_("Такой текст уже есть в списке шаблонов"))
            else:
                template = DefaultAnswer(text=message.text, bot=bot)
                await template.save()

    await send_bot_templates_menu(bot, chat_id=message.chat.id)


@dp.callback_query(MenuCallback.filter())
async def callback(call: types.CallbackQuery, callback_data: MenuCallback, state: FSMContext):
    level = callback_data.level

    if level == "0":
        return await send_bots_menu(call.message.chat.id, call.from_user.id, call)

    bot_id = callback_data.bot_id
    bot = await Bot.get_or_none(id=bot_id)
    if not bot or (await bot.owner).telegram_id != call.from_user.id:
        await call.answer(_("У вас нет прав на этого бота"), show_alert=True)
        return

    if level == "1":
        await state.clear()
        return await send_bot_menu(bot, call)

    operation = callback_data.operation
    if level == "2":
        await state.clear()
        if operation == "chat":
            return await send_chats_menu(bot, call)
        if operation == "delete":
            return await send_bot_delete_menu(bot, call)
        if operation == "stat":
            return await send_bot_statistic_menu(bot, call)
        if operation == "settings":
            return await send_bot_settings_menu(bot, call)
        if operation == "go_mailing":
            if bot.last_mailing_at and bot.last_mailing_at >= datetime.now(tz=timezone.utc) - timedelta(minutes=5):
                return await call.answer(_("Рассылка была совсем недавно, подождите немного"), show_alert=True)
            if not await bot.mailing_users:
                return await call.answer(_("Нет пользователей для рассылки"))
            await state.set_state("wait_mailing_text")
            await state.update_data(bot_id=bot.id)
            return await send_bot_mailing_menu(bot, call)
        if operation == "text":
            await state.set_state("wait_start_text")
            await state.update_data(bot_id=bot.id)
            return await send_bot_text_menu(bot, call, state=state)

    if level == "3":
        if operation == "delete_yes":
            return await bot_actions.delete_bot(bot, call)
        if operation == "mailing":
            await bot_actions.mailing(bot, call)
            return await send_bot_settings_menu(bot, call)
        if operation == "go_go_mailing":
            if (await state.get_state()) == "wait_mailing_text":
                mailing_data = await state.get_data()
                await state.clear()

                if bot.last_mailing_at and bot.last_mailing_at >= datetime.now(tz=timezone.utc) - timedelta(minutes=5):
                    return await call.answer(_("Рассылка была совсем недавно, подождите немного"), show_alert=True)
                if not await bot.mailing_users:
                    return await call.answer(_("Нет пользователей для рассылки"))

                if mailing_data.get("mailing_zhugram_file_id"):
                    mailing_data["mailing_data"] = await _download(mailing_data["mailing_zhugram_file_id"])
                    if mailing_data["mailing_data"] is None:
                        return await call.answer(_("Не удалось загрузить файл (слишком большой размер?)"),
                                                 show_alert=True)

                await call.answer(_("Рассылка запущена"))
                count = await bot_actions.go_mailing(bot, mailing_data)
                return await call.message.answer(_("Рассылка завершена, отправлено {0} сообщений").format(count))
            else:
                return await call.answer(_("Устарело, создайте новую рассылку"))
        if operation == "chat":
            return await bot_actions.select_chat(bot, call, callback_data.chat)
        if operation == "threads":
            await bot_actions.threads(bot, call)
            return await send_bot_settings_menu(bot, call)
        if operation == "antiflood":
            await bot_actions.antiflood(bot, call)
            return await send_bot_settings_menu(bot, call)
        if operation == "additional_info":
            await bot_actions.additional_info(bot, call)
            return await send_bot_settings_menu(bot, call)
        if operation == "always_second_message":
            await bot_actions.always_second_message(bot, call)
            return await send_bot_settings_menu(bot, call)
        if operation == "mailing":
            await bot_actions.mailing(bot, call)
            return await send_bot_settings_menu(bot, call)
        if operation == "tags":
            await bot_actions.tags(bot, call)
            return await send_bot_settings_menu(bot, call)
        if operation == "topics":
            if await bot_actions.topics(bot, call):
                await send_bot_settings_menu(bot, call)
            return
        if operation == "thread_interrupt":
            await bot_actions.thread_interrupt(bot, call)
            return await send_bot_settings_menu(bot, call)
        if operation == "olgram_text":
            await bot_actions.olgram_text(bot, call)
            return await send_bot_settings_menu(bot, call)
        if operation == "reset_text":
            await bot_actions.reset_bot_text(bot, call, state)
            return await send_bot_text_menu(bot, call, state=state)
        if operation.startswith("slang_"):
            lang = operation.replace("slang_", "")
            if lang == "none" or lang in languages:
                await state.update_data(lang=lang)
            return await send_bot_text_menu(bot, call, state=state)
        if operation == "next_text":
            await state.set_state("wait_second_text")
            await state.update_data(bot_id=bot.id)
            return await send_bot_second_text_menu(bot, call, state=state)
        if operation.startswith("alang_"):
            lang = operation.replace("alang_", "")
            if lang == "none" or lang in languages:
                await state.update_data(lang=lang)
            return await send_bot_second_text_menu(bot, call, state=state)
        if operation == "reset_second_text":
            await bot_actions.reset_bot_second_text(bot, call, state)
            return await send_bot_second_text_menu(bot, call, state=state)
        if operation == "templates":
            await state.set_state("wait_template")
            await state.update_data(bot_id=bot.id)
            return await send_bot_templates_menu(bot, call)
