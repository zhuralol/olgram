"""An operator answers in the group of a feedback bot."""
from datetime import timedelta

import pytest

from zhugram.models.models import BannedUser
from tests.support.updates import bot_user, edited, group, message, private_chat, user
from tests.support.wait import eventually

GROUP_ID = -1001
PERSON_ID = 7
OPERATOR = user(100, first_name="Olga", last_name="O.")


@pytest.fixture
async def bot(make_bot):
    return await make_bot(group_id=GROUP_ID)


@pytest.fixture
def relay_from_person(tg, relay, redis_client, bot):
    """Relay a person's message to the group and return the id it got there"""
    async def send() -> int:
        await relay(bot, message(user(PERSON_ID), private_chat(PERSON_ID), "hi"))
        [call] = await tg.wait_for("forwardMessage")

        async def is_remembered():
            return redis_client.exists(f"{bot.id}_{GROUP_ID}_{call.result['message_id']}")

        await eventually(is_remembered)
        return call.result["message_id"]

    return send


def reply(text, message_id, author=None):
    """The operator's reply to a message of the bot, or of another `author`"""
    target = message(author or bot_user(), group(GROUP_ID), "hi")["message"]
    target["message_id"] = message_id
    return message(OPERATOR, group(GROUP_ID), text, reply_to_message=target)


async def test_reply_is_copied_to_the_person(tg, relay, bot, relay_from_person):
    update = reply("hello", await relay_from_person())

    await relay(bot, update)

    [copy] = await tg.wait_for("copyMessage")
    assert copy.params["chat_id"] == "7"
    assert copy.params["from_chat_id"] == str(GROUP_ID)
    assert copy.params["message_id"] == str(update["message"]["message_id"])

    async def is_counted():
        await bot.refresh_from_db()
        return bot.outgoing_messages_count

    assert await eventually(is_counted) == 1


async def test_reply_after_upgrade(tg, relay, bot, redis_client):
    """Keys written by an earlier version keep working"""
    redis_client.set(f"{bot.id}_{GROUP_ID}_555", "7")

    await relay(bot, reply("hello", 555))

    [copy] = await tg.wait_for("copyMessage")
    assert copy.params["chat_id"] == "7"


async def test_message_without_a_reply_is_ignored(tg, relay, bot):
    assert await relay(bot, message(OPERATOR, group(GROUP_ID), "between us")) == 200

    await tg.settle()
    assert tg.calls == []


async def test_reply_to_a_colleague_is_ignored(tg, relay, bot, redis_client):
    redis_client.set(f"{bot.id}_{GROUP_ID}_555", "7")

    assert await relay(bot, reply("agree", 555, author=user(101))) == 200

    await tg.settle()
    assert tg.calls == []


async def test_reply_to_an_unknown_message(tg, relay, bot):
    await relay(bot, reply("hello", 555))

    [answer] = await tg.wait_for("sendMessage")
    assert answer.params["chat_id"] == str(GROUP_ID)
    assert "автор не найден" in answer.params["text"]
    await tg.settle()
    assert tg.of("copyMessage") == []


async def test_ban_and_unban(tg, relay, bot, relay_from_person):
    message_id = await relay_from_person()

    await relay(bot, reply("/ban", message_id))
    [banned] = await tg.wait_for("sendMessage")
    assert banned.params["text"] == "Пользователь заблокирован"
    assert await BannedUser.filter(bot=bot, telegram_id=PERSON_ID).count() == 1

    await relay(bot, reply("/unban", message_id))
    [_, unbanned] = await tg.wait_for("sendMessage", count=2)
    assert unbanned.params["text"] == "Пользователь разбанен"
    assert await BannedUser.all().count() == 0

    await tg.settle()
    assert tg.of("copyMessage") == []


async def test_tag_is_added_to_the_next_message(tg, relay, bot, relay_from_person):
    bot.enable_tags = True
    await bot.save()
    message_id = await relay_from_person()

    await relay(bot, reply("/tag vip", message_id))
    [answer] = await tg.wait_for("sendMessage")
    assert answer.params["text"] == "Тег выставлен"

    await relay(bot, message(user(PERSON_ID), private_chat(PERSON_ID), "it's me"))
    [_, tagged] = await tg.wait_for("sendMessage", count=2)
    assert tagged.params["chat_id"] == str(GROUP_ID)
    assert tagged.params["text"] == "it's me\n\nvip"


@pytest.mark.parametrize("code, description, answer", [
    (403, "Forbidden: bot was blocked by the user",
     "<i>Невозможно переслать сообщение (автор заблокировал бота?)</i>"),
    (400, "Bad Request: chat not found", "<i>Невозможно переслать сообщение</i>"),
], ids=["blocked", "other"])
async def test_operator_is_told_about_a_failed_copy(tg, relay, bot, redis_client, code, description, answer):
    redis_client.set(f"{bot.id}_{GROUP_ID}_555", "7")
    tg.fail("copyMessage", description, code=code)
    update = reply("hello", 555)

    await relay(bot, update)

    [call] = await tg.wait_for("sendMessage")
    assert call.params["chat_id"] == str(GROUP_ID)
    assert call.params["text"] == answer
    assert call.params["reply_to_message_id"] == str(update["message"]["message_id"])


async def test_edited_reply_is_edited_for_the_person(tg, relay, bot, redis_client):
    redis_client.set(f"{bot.id}_{GROUP_ID}_555", "7")
    update = reply("helo", 555)
    await relay(bot, update)
    [copy] = await tg.wait_for("copyMessage")

    async def is_remembered():
        return redis_client.exists(f"em_{bot.id}_{GROUP_ID}_{update['message']['message_id']}")

    await eventually(is_remembered)
    await relay(bot, edited(update, text="hello"))

    [edit] = await tg.wait_for("editMessageText")
    assert edit.params["chat_id"] == "7"
    assert edit.params["message_id"] == str(copy.result["message_id"])
    assert edit.params["text"] == "hello"
    await tg.settle()
    assert len(tg.of("copyMessage")) == 1


async def test_relayed_message_is_remembered_for_180_days(bot, redis_client, relay_from_person):
    message_id = await relay_from_person()

    key = f"{bot.id}_{GROUP_ID}_{message_id}"
    assert redis_client.get(key) == "7"
    assert timedelta(days=179) < timedelta(milliseconds=redis_client.pttl(key)) <= timedelta(days=180)


async def test_same_message_number_in_another_chat_is_not_a_reply(tg, relay, bot, redis_client):
    """The bot moved here from another chat, where its message 555 came from the person"""
    redis_client.set(f"{bot.id}_-1009_555", "7")

    await relay(bot, reply("hello", 555))

    [answer] = await tg.wait_for("sendMessage")
    await tg.settle()
    assert "автор не найден" in answer.params["text"]
    assert tg.of("copyMessage") == []


@pytest.mark.parametrize("age, is_found", [(timedelta(minutes=1), True), (timedelta(hours=1), False)])
async def test_key_of_the_previous_version(tg, relay, bot, redis_client, age, is_found):
    """It has no chat, so it counts only if it was written when the bot sent the message"""
    redis_client.set(f"{bot.id}_555", "7", px=timedelta(days=180) - age)

    await relay(bot, reply("hello", 555))

    await tg.wait_for("copyMessage" if is_found else "sendMessage")
    await tg.settle()
    assert len(tg.of("copyMessage")) == int(is_found)


async def test_operators_of_the_previous_chat_cannot_edit_sent_replies(tg, relay, bot, redis_client):
    update = reply("helo", 555)
    redis_client.set(f"em_{bot.id}_{GROUP_ID}_{update['message']['message_id']}", "7;700")
    bot.group_chat = None
    await bot.save()

    await relay(bot, edited(update, text="hello"))

    await tg.settle()
    assert tg.of("editMessageText") == []
