"""Messages of people when topics are on."""
import asyncio

import pytest
from aiogram.types import Chat
from tortoise.exceptions import IntegrityError

from zhugram.models.models import BannedUser, Bot, GroupChat, PersonTopic
from server.topics import topic_name
from tests.relay.topics_support import GROUP_ID, PERSON_ID, THREAD, from_person, make_topic, photo
from tests.support.updates import edited
from tests.support.wait import eventually


@pytest.fixture
async def bot(make_bot):
    return await make_bot(group_id=GROUP_ID, enable_topics=True)


async def test_topic_rows(make_bot):
    bot = await make_bot(group_id=GROUP_ID)
    assert bot.enable_topics is False
    await make_topic(bot)
    with pytest.raises(IntegrityError):
        await make_topic(bot, thread=34)
    with pytest.raises(IntegrityError):
        await make_topic(bot, person_id=8)

    await bot.delete()
    assert not await PersonTopic.exists()


async def test_topics_go_with_the_group(bot):
    await make_topic(bot)
    await Bot.filter(id=bot.id).update(group_chat_id=None)
    await (await GroupChat.get(chat_id=GROUP_ID)).delete()
    assert not await PersonTopic.exists()


async def test_first_message_creates_a_topic_and_the_second_uses_it(tg, relay, bot):
    await relay(bot, from_person("one"))
    [first] = await tg.wait_for("copyMessage")
    await relay(bot, from_person("two"))
    _, second = await tg.wait_for("copyMessage", count=2)

    [created] = tg.of("createForumTopic")
    assert (created.params["chat_id"], created.params["name"]) == (str(GROUP_ID), "Anna K.")
    thread = str(created.result["message_thread_id"])
    assert first.params["message_thread_id"] == second.params["message_thread_id"] == thread
    topic = await PersonTopic.get(bot=bot)
    assert (topic.telegram_id, str(topic.thread_id)) == (PERSON_ID, thread)
    assert tg.of("forwardMessage") == tg.of("sendMessage") == []

    async def is_counted():
        await bot.refresh_from_db()
        return bot.incoming_messages_count == 2
    await eventually(is_counted)


async def test_people_and_bots_have_their_own_topics(tg, relay, bot, make_bot):
    other = await make_bot(group_id=GROUP_ID, enable_topics=True, token="2000:BBB")
    await relay(bot, from_person("a"))
    await relay(bot, from_person("b", person_id=8))
    await relay(other, from_person("c"))

    await tg.wait_for("copyMessage", count=3)
    assert len(tg.of("createForumTopic")) == await PersonTopic.all().count() == 3


async def test_concurrent_first_messages_share_one_topic(tg, relay, bot):
    release = tg.hold("createForumTopic")
    await asyncio.gather(*(relay(bot, from_person(str(i))) for i in range(5)))
    await tg.settle()
    release.set()

    copies = await tg.wait_for("copyMessage", count=5)
    assert len(tg.of("createForumTopic")) == 1
    assert len({call.params["message_thread_id"] for call in copies}) == 1


@pytest.mark.parametrize("first_name, last_name, name", [
    ("Anna", "K.", "Anna K."), ("x" * 200, None, "x" * 128), ("\u3164", None, "ID 7"),
    ("\u200b\u2800", "\u200d", "ID 7"),
    ("Анна\n", "🦊", "Анна 🦊"),
])
def test_topic_name(first_name, last_name, name):
    assert topic_name(Chat(id=7, type="private", first_name=first_name, last_name=last_name)) == name


async def test_info_is_shown_once(tg, relay, make_bot):
    bot = await make_bot(group_id=GROUP_ID, enable_topics=True, enable_additional_info=True)
    await relay(bot, from_person("one"))
    await tg.wait_for("copyMessage")
    await relay(bot, from_person("two"))
    await tg.wait_for("copyMessage", count=2)

    [info] = tg.of("sendMessage")
    assert "#ID7" in info.params["text"]
    assert info.params["message_thread_id"] == str((await PersonTopic.get()).thread_id)
    assert [call.method for call in tg.calls][:3] == ["createforumtopic", "sendmessage", "copymessage"]


async def test_tags(tg, relay, make_bot, redis_client):
    bot = await make_bot(group_id=GROUP_ID, enable_topics=True, enable_tags=True)
    await make_topic(bot)
    redis_client.set(f"tag_{bot.id}_{PERSON_ID}", "vip")

    await relay(bot, from_person("hi"))
    [text] = await tg.wait_for("sendMessage")
    await relay(bot, from_person(photo=photo()))
    _, tag = await tg.wait_for("sendMessage", count=2)

    assert text.params["text"] == "hi\n\nvip"
    assert tag.params["text"] == "vip"
    assert len(tg.of("copyMessage")) == 1
    assert {call.params["message_thread_id"] for call in tg.calls} == {str(THREAD)}


async def test_deleted_topic_is_replaced(tg, relay, bot):
    await make_topic(bot)
    tg.fail("copyMessage", "Bad Request: message thread not found")

    await relay(bot, from_person("hi"))

    _, copy = await tg.wait_for("copyMessage", count=2)
    [created] = tg.of("createForumTopic")
    assert copy.params["message_thread_id"] == str(created.result["message_thread_id"])
    assert (await PersonTopic.get()).thread_id == created.result["message_thread_id"]


async def test_deleted_topic_is_replaced_once(tg, relay, bot):
    await make_topic(bot)
    tg.fail("copyMessage", "Bad Request: message thread not found", times=3)

    await asyncio.gather(*(relay(bot, from_person(str(i))) for i in range(3)))

    await tg.wait_for("copyMessage", count=6)
    assert len(tg.of("createForumTopic")) == 1


@pytest.mark.parametrize("error", [None, "Bad Request: TOPIC_NOT_MODIFIED"])
async def test_closed_topic_is_reopened(tg, relay, bot, error):
    await make_topic(bot, is_closed=True)
    if error:
        tg.fail("reopenForumTopic", error)

    await relay(bot, from_person("hi"))

    await tg.wait_for("copyMessage")
    assert [call.method for call in tg.calls] == ["reopenforumtopic", "copymessage"]
    assert not (await PersonTopic.get()).is_closed


async def test_topic_closed_without_our_knowledge(tg, relay, bot):
    await make_topic(bot)
    tg.fail("copyMessage", "Bad Request: TOPIC_CLOSED")

    await relay(bot, from_person("hi"))

    await tg.wait_for("copyMessage", count=2)
    assert [call.method for call in tg.calls] == ["copymessage", "reopenforumtopic", "copymessage"]


async def test_without_rights_messages_go_to_the_group(tg, relay, bot):
    tg.fail("createForumTopic", "Bad Request: not enough rights to create a topic", times=2)

    await relay(bot, from_person("one"))
    await tg.wait_for("sendMessage")
    await relay(bot, from_person("two"))
    forwards = await tg.wait_for("forwardMessage", count=2)
    await tg.settle()

    assert all("message_thread_id" not in call.params for call in forwards)
    [notice] = tg.of("sendMessage")
    assert notice.params["chat_id"] == str(GROUP_ID)
    assert "Не удаётся доставить сообщение в тему" in notice.params["text"]


async def test_message_that_cannot_be_copied_is_forwarded(tg, relay, bot):
    await make_topic(bot)
    tg.fail("copyMessage", "Bad Request: message can't be copied")

    await relay(bot, from_person("hi"))

    [forward] = await tg.wait_for("forwardMessage")
    assert forward.params["message_thread_id"] == str(THREAD)


@pytest.mark.parametrize("description, code, parameters, text", [
    ("Forbidden: bot was kicked from the supergroup chat", 403, None, "Не удаётся связаться с владельцем бота"),
    ("Bad Request: chat not found", 400, None, "Не удаётся связаться с владельцем бота"),
    ("Too Many Requests", 429, {"retry_after": 5}, "Слишком много сообщений, подождите одну минуту"),
])
@pytest.mark.parametrize("method", ["createForumTopic", "copyMessage"])
async def test_person_knows_that_the_message_was_not_delivered(tg, relay, bot, method, description, code, parameters,
                                                               text):
    tg.fail(method, description, code=code, parameters=parameters)

    await relay(bot, from_person("hi"))

    [answer] = await tg.wait_for("sendMessage")
    assert (answer.params["chat_id"], answer.params["text"]) == (str(PERSON_ID), text)


async def test_ban_antiflood_and_second_text(tg, relay, make_bot):
    bot = await make_bot(group_id=GROUP_ID, enable_topics=True, enable_antiflood=True, second_text="Thanks")
    await relay(bot, from_person("one"))
    [thanks] = await tg.wait_for("sendMessage")
    await relay(bot, from_person("two"))
    _, flood = await tg.wait_for("sendMessage", count=2)
    await BannedUser.create(bot=bot, telegram_id=PERSON_ID)
    await relay(bot, from_person("three"))
    *_, ban = await tg.wait_for("sendMessage", count=3)

    assert thanks.params["text"] == "Thanks"
    assert "Слишком много" in flood.params["text"]
    assert "заблокированы" in ban.params["text"]
    assert len(tg.of("copyMessage")) == 1


async def test_personal_chat_works_as_before(tg, relay, make_bot):
    bot = await make_bot(enable_topics=True)
    await relay(bot, from_person("hi"))
    [forward] = await tg.wait_for("forwardMessage")
    assert forward.params["chat_id"] == "100"


async def test_edited_message_comes_again_but_a_moving_location_does_not(tg, relay, bot):
    await make_topic(bot)
    await relay(bot, edited(from_person("hi"), text="hi!"))
    await tg.wait_for("copyMessage")
    await relay(bot, edited(from_person(location={"latitude": 1.0, "longitude": 1.0})))
    await tg.settle()
    assert len(tg.of("copyMessage")) == 1


async def test_person_knows_about_an_unsupported_type(tg, relay, bot, make_bot):
    dice = {"emoji": "🎲", "value": 3}
    await relay(bot, from_person(dice=dice))
    [answer] = await tg.wait_for("sendMessage")
    assert answer.params == {"chat_id": str(PERSON_ID), "text": "Этот тип сообщений нельзя переслать"}

    without_topics = await make_bot(group_id=GROUP_ID, token="2000:BBB")
    await relay(without_topics, from_person(dice=dice))
    await tg.settle()
    assert len(tg.calls) == 1


@pytest.mark.parametrize("enable_topics, has_row, is_permanent", [
    (True, False, True), (False, True, True), (False, False, False)])
async def test_security_policy(tg, relay, make_bot, enable_topics, has_row, is_permanent):
    bot = await make_bot(group_id=GROUP_ID, enable_topics=enable_topics)
    if has_row:
        await make_topic(bot)

    await relay(bot, from_person("/security_policy"))

    [answer] = await tg.wait_for("sendMessage")
    assert ("бессрочно" in answer.params["text"]) is is_permanent
    assert ("180 дней после" in answer.params["text"]) is not is_permanent


async def test_topic_belongs_to_the_group(tg, relay, bot):
    """After a move to another group people get new topics there"""
    await make_topic(bot)
    new_group = await GroupChat.create(chat_id=-1002, name="New")
    await Bot.filter(id=bot.id).update(group_chat_id=new_group.id)
    await relay(bot, from_person("hi"))
    [copy] = await tg.wait_for("copyMessage")
    assert copy.params["chat_id"] == "-1002"
    assert len(tg.of("createForumTopic")) == 1
