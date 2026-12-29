"""/addbot: a person sends a token and gets a feedback bot."""
import pytest

from zhugram.models.models import Bot
from tests.support.screen import is_true, sent_texts
from tests.support.stack import dialogs, feed_constructor
from tests.support.updates import group, message, private_chat, user

OWNER_ID = 100
TOKEN = "123456789:" + "A" * 35


async def write(text):
    await feed_constructor(message(user(OWNER_ID), private_chat(OWNER_ID), text))


async def test_valid_token(tg):
    await write("/addbot")
    await write(f"Use this token to access the HTTP API: {TOKEN} Keep it secure")  # forwarded from BotFather

    bot = await Bot.get().prefetch_related("owner")
    assert bot.token == Bot.encrypted_token(TOKEN) != TOKEN
    assert bot.decrypted_token() == TOKEN
    assert (bot.name, bot.owner.telegram_id) == ("test_bot", OWNER_ID)
    [webhook] = tg.of("setWebhook")
    assert webhook.token == TOKEN
    assert webhook.params["url"] == f"https://example.org:443/{bot.code}"
    assert is_true(webhook.params["drop_pending_updates"])
    assert webhook.params["max_connections"] == "1"
    assert sent_texts(tg)[1:] == ["Бот добавлен! Список ваших ботов: /mybots"]


async def test_dialog_ends_when_the_bot_is_added(tg):
    await write("/addbot")
    await write(TOKEN)
    await write("hello")

    assert len(sent_texts(tg)) == 2


async def test_text_without_a_token(tg):
    await write("/addbot")
    await write("hello")

    assert sent_texts(tg)[1].startswith("Это не токен бота.")
    assert not await Bot.exists()

    await write(TOKEN)  # the dialog goes on
    assert await Bot.exists()


async def test_token_rejected_by_telegram(tg):
    await write("/addbot")
    tg.fail("getMe", "Unauthorized", code=401)
    await write(TOKEN)

    assert sent_texts(tg)[1:] == ["Не удалось запустить этого бота: неверный токен"]
    assert not await Bot.exists()


async def test_token_that_is_already_added(tg, make_bot):
    await make_bot(owner_id=5, token=TOKEN)

    await write("/addbot")
    await write(TOKEN)

    assert sent_texts(tg)[1:] == ["Такой бот уже есть в базе данных"]
    assert await Bot.all().count() == 1


@pytest.mark.parametrize("bot_count, reply", [
    (9, "Чтобы подключить бот, вам нужно выполнить три действия:"),
    (10, "У вас уже слишком много ботов."),
])
async def test_limit_of_bots(tg, make_bot, bot_count, reply):
    for number in range(bot_count):
        await make_bot(owner_id=OWNER_ID, token=f"{1000 + number}:AAA")

    await write("/addbot")

    [text] = sent_texts(tg)
    assert text.startswith(reply)


@pytest.mark.parametrize("command", ["/addbot", "/mybots"])
async def test_anonymous_admins_are_sent_to_the_private_chat(tg, make_bot, command):
    """Telegram gives all of them the same id, so they would share their bots"""
    anonymous = {"id": 1087968824, "is_bot": True, "first_name": "Group", "username": "GroupAnonymousBot"}
    await make_bot(owner_id=anonymous["id"], name="not_yours")

    await feed_constructor(message(anonymous, group(), command, sender_chat=group()))

    assert sent_texts(tg) == ["Напишите мне в личные сообщения: анонимные администраторы для меня неразличимы"]
    assert not any(dialogs())


@pytest.mark.parametrize("method, description, code", [
    ("setWebhook", "Bad Request: bad webhook: Failed to resolve host: No address associated with hostname", 400),
    ("deleteWebhook", "Internal Server Error", 500),
    ("setMyCommands", "Too Many Requests", 429),
])
async def test_bot_that_cannot_be_connected_is_not_kept(tg, method, description, code):
    await write("/addbot")
    tg.fail(method, description, code=code, parameters={"retry_after": 5} if code == 429 else None)
    await write(TOKEN)

    [answer] = sent_texts(tg)[1:]
    assert answer.startswith("Не удалось подключить бота к серверу")
    assert not await Bot.exists()
    assert tg.of("deleteWebhook")[-1].token == TOKEN  # nothing is left at Telegram either

    await write(TOKEN)  # the dialog goes on
    assert sent_texts(tg)[-1].startswith("Бот добавлен!")
    assert await Bot.exists()
