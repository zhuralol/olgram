"""A person writes to a feedback bot."""
import asyncio

import pytest

from zhugram.models.models import BannedUser, BotStartMessage, MailingUser
from tests.support.updates import message, private_chat, user
from tests.support.wait import eventually

OWNER_ID = 100
PERSON_ID = 7
GROUP_ID = -1001
TOO_MANY = "Слишком много сообщений, подождите одну минуту"
UNREACHABLE = "Не удаётся связаться с владельцем бота"
INFO = "Сообщение от пользователя Anna K. | #ID7 | lang: ru"
PHOTO = [{"file_id": "photo-1", "file_unique_id": "u1", "width": 90, "height": 90, "file_size": 100}]


def from_person(text=None, language_code="ru", **extra):
    return message(user(PERSON_ID, language_code=language_code), private_chat(PERSON_ID), text, **extra)


def sent_to(tg, chat_id):
    """Texts sent to the chat"""
    return [call.params["text"] for call in tg.of("sendmessage") if call.params["chat_id"] == str(chat_id)]


async def test_text_is_forwarded_to_the_owner(tg, relay, make_bot):
    bot = await make_bot(owner_id=OWNER_ID)
    update = from_person("hi")

    assert await relay(bot, update) == 200

    await tg.settle()
    [call] = tg.calls
    assert call.method == "forwardmessage"
    assert call.params["chat_id"] == "100"
    assert call.params["from_chat_id"] == "7"
    assert call.params["message_id"] == str(update["message"]["message_id"])


async def test_message_that_cannot_be_forwarded_is_copied(tg, relay, make_bot):
    bot = await make_bot(owner_id=OWNER_ID)
    tg.fail("forwardMessage", "Bad Request: message can't be forwarded")

    await relay(bot, from_person("hi"))

    [copy] = await tg.wait_for("copyMessage")
    assert copy.params["chat_id"] == "100"
    assert copy.params["from_chat_id"] == "7"


async def test_additional_info_is_added_to_text(tg, relay, make_bot):
    bot = await make_bot(enable_additional_info=True)

    await relay(bot, from_person("hi"))

    [call] = await tg.wait_for("sendMessage")
    assert call.params["chat_id"] == "100"
    assert call.params["text"] == f"hi\n\n{INFO}"


async def test_additional_info_goes_before_a_photo(tg, relay, make_bot):
    bot = await make_bot(enable_additional_info=True)

    await relay(bot, from_person(photo=PHOTO))

    [copy] = await tg.wait_for("copyMessage")
    [info] = tg.of("sendMessage")
    assert info.params["text"] == INFO
    assert copy.params["chat_id"] == "100"
    assert copy.params["reply_to_message_id"] == str(info.result["message_id"])


async def test_additional_info_names_a_hidden_forward_sender(tg, relay, make_bot):
    bot = await make_bot(enable_additional_info=True)

    await relay(bot, from_person(
        "hi", forward_date=1700000000, forward_sender_name="Hidden",
        forward_origin={"type": "hidden_user", "date": 1700000000, "sender_user_name": "Hidden"}))

    [call] = await tg.wait_for("sendMessage")
    assert "| fwd: Hidden" in call.params["text"]


async def test_thread_continues_with_replies_to_the_first_message(tg, relay, make_bot):
    bot = await make_bot(group_id=GROUP_ID, enable_threads=True)

    await relay(bot, from_person("one"))
    [first] = await tg.wait_for("forwardMessage")
    await tg.settle()
    await relay(bot, from_person("two"))

    [second] = await tg.wait_for("copyMessage")
    assert first.params["chat_id"] == second.params["chat_id"] == str(GROUP_ID)
    assert second.params["reply_to_message_id"] == str(first.result["message_id"])


async def test_thread_restarts_when_its_first_message_is_gone(tg, relay, make_bot):
    bot = await make_bot(group_id=GROUP_ID, enable_threads=True)

    await relay(bot, from_person("one"))
    await tg.wait_for("forwardMessage")
    await tg.settle()
    tg.fail("copyMessage", "Bad Request: message to be replied not found")
    await relay(bot, from_person("two"))
    [_, new_first] = await tg.wait_for("forwardMessage", count=2)
    await tg.settle()
    await relay(bot, from_person("three"))

    [_, third] = await tg.wait_for("copyMessage", count=2)
    assert third.params["reply_to_message_id"] == str(new_first.result["message_id"])


async def test_banned_person_is_told_so(tg, relay, make_bot):
    bot = await make_bot()
    await BannedUser.create(telegram_id=PERSON_ID, bot=bot)

    await relay(bot, from_person("hi"))

    await tg.wait_for("sendMessage")
    await tg.settle()
    assert len(tg.calls) == 1
    assert sent_to(tg, PERSON_ID) == ["Вы заблокированы в этом боте"]


async def test_antiflood_stops_the_second_message(tg, relay, make_bot):
    bot = await make_bot(enable_antiflood=True)

    await relay(bot, from_person("one"))
    await tg.wait_for("forwardMessage")
    await relay(bot, from_person("two"))

    await tg.wait_for("sendMessage")
    await tg.settle()
    assert sent_to(tg, PERSON_ID) == [TOO_MANY]
    assert len(tg.of("forwardMessage")) == 1


@pytest.mark.parametrize("code, description, parameters, answer", [
    (403, "Forbidden: bot was blocked by the user", None, UNREACHABLE),
    (400, "Bad Request: chat not found", None, UNREACHABLE),
    (429, "Too Many Requests: retry after 5", {"retry_after": 5}, TOO_MANY),
], ids=["forbidden", "chat not found", "flood control"])
async def test_person_is_told_about_a_failed_forward(tg, relay, make_bot, code, description, parameters, answer):
    bot = await make_bot()
    tg.fail("forwardMessage", description, code=code, parameters=parameters)

    await relay(bot, from_person("hi"))

    await tg.wait_for("sendMessage")
    await tg.settle()
    assert sent_to(tg, PERSON_ID) == [answer]
    assert len(tg.of("forwardMessage")) == 1


@pytest.mark.parametrize("always, expected", [(False, ["Thanks"]), (True, ["Thanks", "Thanks"])],
                         ids=["once", "always"])
async def test_second_text(tg, relay, make_bot, always, expected):
    bot = await make_bot(second_text="Thanks", enable_always_second_message=always)

    await relay(bot, from_person("one"))
    await tg.wait_for("sendMessage")
    assert sent_to(tg, PERSON_ID) == ["Thanks"]
    await relay(bot, from_person("two"))

    await tg.wait_for("forwardMessage", count=2)
    await tg.settle()
    assert sent_to(tg, PERSON_ID) == expected


async def test_start_answers_in_the_language_of_the_person(tg, relay, make_bot):
    bot = await make_bot(start_text="Привет", enable_olgram_text=False)
    await BotStartMessage.create(bot=bot, locale="en", text="Hello")

    await relay(bot, from_person("/start", language_code="en"))

    await tg.wait_for("sendMessage")
    await tg.settle()
    assert sent_to(tg, PERSON_ID) == ["Hello"]
    assert len(tg.calls) == 1


async def test_security_policy_is_not_relayed(tg, relay, make_bot):
    bot = await make_bot()

    await relay(bot, from_person("/security_policy"))

    await tg.wait_for("sendMessage")
    await tg.settle()
    [text] = sent_to(tg, PERSON_ID)
    assert "Политика конфиденциальности" in text
    assert "180 дней" in text
    assert "заблокирует" in text
    assert len(tg.calls) == 1


async def test_mailing_remembers_a_person_once(tg, relay, make_bot):
    bot = await make_bot(enable_mailing=True)

    await relay(bot, from_person("one"))
    await eventually(lambda: MailingUser.filter(bot=bot, telegram_id=PERSON_ID).count())
    await relay(bot, from_person("two"))

    await tg.wait_for("forwardMessage", count=2)
    await tg.settle()
    assert await MailingUser.all().count() == 1


async def test_incoming_messages_are_counted(tg, relay, make_bot):
    bot = await make_bot()

    await relay(bot, from_person("hi"))

    async def is_counted():
        await bot.refresh_from_db()
        return bot.incoming_messages_count

    assert await eventually(is_counted) == 1


async def test_two_bots_at_once_do_not_mix(tg, relay, make_bot):
    first = await make_bot(owner_id=100, token="1000:AAA")
    second = await make_bot(owner_id=200, token="2000:BBB")

    to_first, to_second = from_person("to first"), from_person("to second")
    await asyncio.gather(relay(first, to_first), relay(second, to_second))

    await tg.wait_for("forwardMessage", count=2)
    await tg.settle()
    assert sorted((call.token, call.method, call.params["chat_id"], call.params["message_id"])
                  for call in tg.calls) == [
        ("1000:AAA", "forwardmessage", "100", str(to_first["message"]["message_id"])),
        ("2000:BBB", "forwardmessage", "200", str(to_second["message"]["message_id"])),
    ]


@pytest.mark.parametrize("language_code, words", [("ru", "180 дней"), ("en", "180 days"), ("uk", "180 днів"),
                                                  ("zh", "180 天")])
async def test_security_policy_is_translated(tg, relay, make_bot, language_code, words):
    bot = await make_bot(enable_tags=True)

    await relay(bot, message(user(PERSON_ID, language_code=language_code), private_chat(PERSON_ID),
                             "/security_policy"))

    [answer] = await tg.wait_for("sendMessage")
    assert answer.params["text"].count(words) == 2  # the cache and the tag
    is_russian = "Оператор может" in answer.params["text"]
    assert is_russian == (language_code == "ru")
