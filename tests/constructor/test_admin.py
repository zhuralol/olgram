"""Commands of the supervisor, and promo codes."""
from uuid import uuid4

import pytest

from zhugram.models.models import Bot, DefaultAnswer, Promo, User
from zhugram.settings import ZhugramSettings
from tests.support.screen import sent_texts
from tests.support.stack import feed_constructor
from tests.support.updates import message, private_chat, user

SUPERVISOR_ID = 1
OWNER_ID = 100


@pytest.fixture(autouse=True)
def supervisor(monkeypatch):
    monkeypatch.setattr(ZhugramSettings, "supervisor_id", lambda: SUPERVISOR_ID)


async def write(text, person_id=SUPERVISOR_ID):
    await feed_constructor(message(user(person_id), private_chat(person_id), text))


@pytest.mark.parametrize("command", ["/info", "/newpromo", "/notifyowner @test_bot"])
async def test_only_for_the_supervisor(tg, make_bot, command):
    await make_bot(owner_id=OWNER_ID)

    await write(command, person_id=2)

    assert sent_texts(tg) == ["Недостаточно прав"]
    assert not await Promo.exists()


async def test_info(tg, make_bot):
    bot = await make_bot(owner_id=OWNER_ID, incoming_messages_count=3, outgoing_messages_count=1)
    await make_bot(owner_id=OWNER_ID, token="1001:AAA", incoming_messages_count=4, outgoing_messages_count=1,
                   enable_olgram_text=False)
    for text in ("one", "two", "three"):
        await DefaultAnswer.create(bot=bot, text=text)
    for _ in range(4):
        await Promo.create()

    await write("/info")

    assert sent_texts(tg) == ["Количество ботов: 2\n"
                              "Количество пользователей (у конструктора): 1\n"
                              "Шаблонов ответов: 3\n"
                              "Входящих сообщений у всех ботов: 7\n"
                              "Исходящих сообщений у всех ботов: 2\n"
                              "Промо-кодов выдано: 4\n"
                              "Рекламную плашку выключили: 1"]


async def test_newpromo(tg):
    await write("/newpromo")

    promo = await Promo.get()
    assert sent_texts(tg) == [f"```{promo.code}```"]


async def test_notifyowner(tg, make_bot):
    await make_bot(owner_id=OWNER_ID)

    await write("/notifyowner @test_bot")
    await write("Please update the bot")
    assert [call.params["chat_id"] for call in tg.of("sendMessage")] == [str(SUPERVISOR_ID)] * 2
    await write("Отправить")

    [notice, report] = tg.of("sendMessage")[2:]
    assert (notice.params["chat_id"], notice.params["text"]) == (str(OWNER_ID), "Please update the bot")
    assert (report.params["chat_id"], report.params["text"]) == (str(SUPERVISOR_ID), "Отправлено")


async def test_delpromo(tg, make_bot):
    bot = await make_bot(owner_id=2, enable_olgram_text=False)
    promo = await Promo.create(owner=await bot.owner)

    await write(f"/delpromo {promo.code}")

    assert sent_texts(tg) == ["Промокод отозван"]
    assert not await Promo.exists()
    assert (await Bot.get(id=bot.id)).enable_olgram_text


async def test_delpromo_with_an_unused_code(tg):
    promo = await Promo.create()

    await write(f"/delpromo {promo.code}")

    assert sent_texts(tg) == ["Промокод отозван"]
    assert not await Promo.exists()


async def test_setpromo_accepts_a_code_once(tg):
    promo = await Promo.create()

    await write(f"/setpromo {promo.code}", person_id=2)
    await write(f"/setpromo {promo.code}", person_id=3)

    assert sent_texts(tg) == ["Промокод активирован! Спасибо 🙌", "Промокод уже использован"]
    assert await (await User.get(telegram_id=2)).is_promo()
    assert not await User.exists(telegram_id=3)


@pytest.mark.parametrize("code", ["hello", str(uuid4())])
async def test_setpromo_with_an_unknown_code(tg, code):
    await write(f"/setpromo {code}", person_id=2)

    assert sent_texts(tg) == ["Промокод не найден"]
