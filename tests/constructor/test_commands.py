"""Simple commands of the Olgram bot, and who may use them."""
import pytest

from tests.support.screen import popups, sent_texts
from tests.support.stack import feed_constructor, limited_access
from tests.support.updates import callback, group, message, private_chat, user

START_TEXT = """\
Olgram Bot — это конструктор ботов обратной связи в Telegram. Подробнее \
<a href="https://olgrambot.readthedocs.io">читайте здесь</a>. Следите за обновлениями \
<a href="https://t.me/civsoc_it">здесь</a>.

Используйте эти команды, чтобы управлять этим ботом:

/addbot - добавить бот
/mybots - управление ботами

/help - помощь"""

HELP_TEXT = """\
Читайте инструкции на нашем сайте https://olgrambot.readthedocs.io
Техническая поддержка: @civsocit_feedback_bot
Версия 0.8"""

NO_BOTS_TEXT = """\
У вас нет добавленных ботов.

Отправьте команду /addbot, чтобы добавить бот."""


def command(text, person_id=2):
    return message(user(person_id), private_chat(person_id), text)


@pytest.mark.parametrize("text, reply", [
    ("/start", START_TEXT),
    ("/START", START_TEXT),
    ("/start@test_bot", START_TEXT),
    ("/help", HELP_TEXT),
    ("/mybots", NO_BOTS_TEXT),
    ("/chatid", "2"),
])
async def test_command(tg, text, reply):
    await feed_constructor(command(text))

    assert sent_texts(tg) == [reply]
    assert tg.of("sendMessage")[0].params["chat_id"] == "2"


async def test_start_is_formatted_as_html(tg):
    await feed_constructor(command("/start"))

    [call] = tg.of("sendMessage")
    assert call.params["parse_mode"].lower() == "html"


async def test_chatid_in_a_group(tg):
    await feed_constructor(message(user(2), group(-1001), "/chatid"))

    assert sent_texts(tg) == ["-1001"]


async def test_command_for_another_bot_is_ignored(tg):
    await feed_constructor(command("/start@other_bot"))

    assert sent_texts(tg) == []


async def test_limited_access_leaves_public_commands_open(tg):
    with limited_access({1}):
        await feed_constructor(command("/help"))

    assert sent_texts(tg) == [HELP_TEXT]


async def test_limited_access_closes_other_commands(tg):
    with limited_access({1}):
        await feed_constructor(command("/addbot", person_id=2))
        await feed_constructor(command("/addbot", person_id=1))

    [refusal, welcome] = sent_texts(tg)
    assert refusal == "Владелец бота ограничил доступ к этому функционалу 😞"
    assert welcome.startswith("Чтобы подключить бот")


async def test_limited_access_closes_buttons(tg, make_bot):
    bot = await make_bot(owner_id=2)

    with limited_access({1}):
        await feed_constructor(callback(user(2), f"menu:3:{bot.id}:threads:0"))

    assert popups(tg) == ["Владелец бота ограничил доступ к этому функционалу😞"]
    await bot.refresh_from_db()
    assert not bot.enable_threads
