"""Operators answer in a group with topics."""
import asyncio

import pytest

from zhugram.models.models import BannedUser, PersonTopic
from server.topic_replies import parse_command
from tests.relay.topics_support import (FORUM, GROUP_ID, OPERATOR, PERSON_ID, THREAD, bot_message, from_person,
                                        in_topic, make_topic, photo)
from tests.support.updates import bot_user, edited, message
from tests.support.wait import eventually

VIDEO_NOTE = {"file_id": "v", "file_unique_id": "v", "length": 100, "duration": 1}
POLL = {"id": "1", "question": "?", "options": [], "total_voter_count": 0, "is_closed": False, "is_anonymous": True,
        "type": "regular", "allows_multiple_answers": False, "allows_revoting": False, "members_only": False}
ANONYMOUS = {"id": 1087968824, "is_bot": True, "first_name": "Group"}


@pytest.fixture
async def bot(make_bot):
    bot = await make_bot(group_id=GROUP_ID, enable_topics=True)
    await make_topic(bot)
    return bot


async def nothing_happens(tg):
    await tg.settle()
    assert tg.calls == []


def in_general(text=None, target=None, **extra):
    return message(OPERATOR, FORUM, text, **({"reply_to_message": target} if target else {}), **extra)


# ---- What is sent

async def test_text_is_sent_and_counted(tg, relay, bot):
    update = in_topic("hello")
    await relay(bot, update)

    [copy] = await tg.wait_for("copyMessage")
    assert (copy.params["chat_id"], copy.params["message_id"]) == ("7", str(update["message"]["message_id"]))

    async def is_counted():
        await bot.refresh_from_db()
        return bot.outgoing_messages_count == 1
    await eventually(is_counted)
    assert len(tg.calls) == 1


@pytest.mark.parametrize("update", [
    lambda: in_topic("ok!"),
    lambda: in_topic(" ! note"),
    lambda: in_topic("/bandana"),
    lambda: in_topic("/start"),
    lambda: in_topic(video_note=VIDEO_NOTE),
    lambda: in_topic("to a colleague", reply_to_message=message(OPERATOR, FORUM, "x")["message"]),
    lambda: in_topic("anonymous", author=ANONYMOUS, sender_chat=FORUM),
])
async def test_sent(tg, relay, bot, update):
    await relay(bot, update())
    await tg.wait_for("copyMessage")
    await tg.settle()
    assert len(tg.calls) == 1


@pytest.mark.parametrize("update", [
    lambda: in_topic("! note"),
    lambda: in_topic("!"),
    lambda: in_topic(caption="! note", photo=photo()),
    lambda: in_topic("! reply", reply_to_message=bot_message(900)),
    lambda: in_topic("hi", thread=99),
    lambda: in_general("hi"),
    lambda: in_general("! note", target=bot_message(900)),
    lambda: in_topic("hi", author={**bot_user("5:X"), "username": "other"}),
    lambda: in_topic("/ban@other_bot"),
    lambda: in_topic(poll=POLL, thread=99),
    lambda: in_general(poll=POLL),
    lambda: in_topic(forum_topic_edited={"name": "New"}),
    lambda: in_topic(pinned_message=bot_message(900)),
])
async def test_not_sent(tg, relay, bot, update):
    assert await relay(bot, update()) == 200
    await nothing_happens(tg)
    assert not await BannedUser.exists()


async def test_topic_of_another_bot(tg, relay, bot, make_bot):
    other = await make_bot(group_id=GROUP_ID, enable_topics=True, token="2000:BBB")
    await relay(other, in_topic("hi"))
    await nothing_happens(tg)


async def test_reply_in_general_to_a_message_relayed_the_old_way(tg, relay, bot, redis_client):
    redis_client.set(f"{bot.id}_{GROUP_ID}_900", "8")
    await relay(bot, in_general("! note", target=bot_message(900)))
    await relay(bot, in_general("hello", target=bot_message(900)))
    [copy] = await tg.wait_for("copyMessage")
    await tg.settle()
    assert copy.params["chat_id"] == "8"
    assert len(tg.calls) == 1


async def test_reply_in_general_without_a_known_author(tg, relay, bot):
    await relay(bot, in_general("hello", target=bot_message(900)))
    [answer] = await tg.wait_for("sendMessage")
    assert "автор не найден" in answer.params["text"]


# ---- Commands and problems

@pytest.mark.parametrize("text, expected", [
    ("/ban", ("ban", "")), ("/ban@Test_Bot", ("ban", "")), ("/ban@other", ("other", "")),
    ("/help@other x", ("other", "")),
    ("/tag  big client", ("tag", "big client")), ("/unban", ("unban", "")), ("/close", ("close", "")),
    ("/bandana", None), ("ban", None),
    ("/help", None), (None, None)])
def test_parse_command(text, expected):
    assert parse_command(text, "test_bot") == expected


async def test_commands_need_no_reply(tg, relay, make_bot, redis_client):
    bot = await make_bot(group_id=GROUP_ID, enable_topics=True, enable_tags=True)
    await make_topic(bot)
    for count, text in enumerate(["/ban@test_bot", "/unban", "/tag vip"], start=1):
        await relay(bot, in_topic(text))
        await tg.wait_for("sendMessage", count=count)
        assert await BannedUser.exists(telegram_id=PERSON_ID) is (text == "/ban@test_bot")

    assert redis_client.get(f"tag_{bot.id}_{PERSON_ID}") == "vip"
    assert [call.params["text"] for call in tg.calls] == ["Пользователь заблокирован", "Пользователь разбанен",
                                                          "Тег выставлен"]
    assert {call.params["message_thread_id"] for call in tg.calls} == {str(THREAD)}


@pytest.mark.parametrize("update, text", [
    (lambda: in_topic("/tag vip"), "Теги выключены в настройках бота"),
    (lambda: in_topic(poll=POLL), "Этот тип сообщений нельзя переслать"),
])
async def test_operator_is_told(tg, relay, bot, update, text):
    await relay(bot, update())
    [answer] = await tg.wait_for("sendMessage")
    assert (answer.params["text"], answer.params["message_thread_id"]) == (text, str(THREAD))
    assert tg.of("copyMessage") == []


@pytest.mark.parametrize("description, code", [
    ("Forbidden: bot was blocked by the user", 403), ("Bad Request: strange", 400), ("Internal Server Error", 500)])
async def test_failed_delivery_is_reported_in_the_topic(tg, relay, bot, description, code):
    tg.fail("copyMessage", description, code=code)
    await relay(bot, in_topic("hi"))
    [answer] = await tg.wait_for("sendMessage")
    assert "Невозможно переслать" in answer.params["text"]
    assert answer.params["message_thread_id"] == str(THREAD)


async def test_closing_and_reopening_is_remembered(relay, bot):
    await relay(bot, in_topic(forum_topic_closed={}))
    assert (await PersonTopic.get()).is_closed
    await relay(bot, in_topic(forum_topic_reopened={}))
    assert not (await PersonTopic.get()).is_closed


async def test_close_command_and_the_next_message(tg, relay, bot):
    await relay(bot, in_topic("/close"))
    [closed] = await tg.wait_for("closeForumTopic")
    await tg.settle()
    assert closed.params == {"chat_id": str(GROUP_ID), "message_thread_id": str(THREAD)}
    assert (await PersonTopic.get()).is_closed

    await relay(bot, from_person("one more question"))
    [copy] = await tg.wait_for("copyMessage")
    assert [call.method for call in tg.calls] == ["closeforumtopic", "reopenforumtopic", "copymessage"]
    assert copy.params["message_thread_id"] == str(THREAD)
    assert not (await PersonTopic.get()).is_closed


async def test_message_that_comes_while_the_topic_is_being_closed(tg, relay, bot):
    release = tg.hold("closeForumTopic")
    await relay(bot, in_topic("/close"))
    await tg.wait_for("closeForumTopic")
    await relay(bot, from_person("wait"))
    await tg.wait_for("copyMessage")
    await tg.settle()
    release.set()
    await tg.wait_for("reopenForumTopic", count=2)
    await tg.settle()
    assert not (await PersonTopic.get()).is_closed


@pytest.mark.parametrize("error, is_closed", [
    ("Bad Request: TOPIC_NOT_MODIFIED", True), ("Bad Request: not enough rights to close the topic", False)])
async def test_close_fails(tg, relay, bot, error, is_closed):
    tg.fail("closeForumTopic", error)
    await relay(bot, in_topic("/close"))
    await tg.wait_for("closeForumTopic")
    await tg.settle()
    assert [call.params["text"].split(".")[0] for call in tg.of("sendMessage")] == (
        [] if is_closed else ["Не удалось закрыть тему"])
    assert (await PersonTopic.get()).is_closed is is_closed
    assert tg.of("copyMessage") == []


async def test_close_outside_of_a_persons_topic(tg, relay, bot, redis_client):
    await relay(bot, in_topic("/close", thread=99))
    await nothing_happens(tg)
    redis_client.set(f"{bot.id}_{GROUP_ID}_900", "8")
    await relay(bot, in_general("/close", target=bot_message(900)))
    [answer] = await tg.wait_for("sendMessage")
    assert answer.params["text"] == "Команда /close работает только в теме пользователя"


# ---- Topics were turned off

@pytest.fixture
async def old_bot(bot):
    bot.enable_topics = False
    await bot.save(update_fields=["enable_topics"])
    return bot


async def test_talk_in_old_topics_is_ignored(tg, relay, old_bot):
    await relay(old_bot, in_topic("hi"))
    await relay(old_bot, in_topic("hi", thread=99))
    await nothing_happens(tg)


async def test_reply_in_an_old_topic_is_sent(tg, relay, old_bot):
    await relay(old_bot, in_topic("! hi", reply_to_message=bot_message(900)))
    [copy] = await tg.wait_for("copyMessage")
    assert copy.params["chat_id"] == "7"


# ---- Edits

@pytest.fixture
def sent(tg, relay, bot):
    """Post a message in the topic, wait until its relay is over, and return the update"""
    async def post(*args, **kwargs):
        update = in_topic(*args, **kwargs)
        await relay(bot, update)
        await tg.settle()
        copies = tg.of("copyMessage")
        tg.calls.clear()
        return update, copies[0].result["message_id"] if copies and copies[0].result else None
    return post


async def test_edited_text(tg, relay, bot, sent):
    update, copy_id = await sent("hello")
    await relay(bot, edited(update, text="bye"))
    [edit] = await tg.wait_for("editMessageText")
    assert (edit.params["chat_id"], edit.params["message_id"], edit.params["text"]) == ("7", str(copy_id), "bye")


async def test_edited_caption_and_file(tg, relay, bot, sent):
    update, copy_id = await sent(photo=photo(), caption="a")
    await relay(bot, edited(update, caption="b"))
    [caption] = await tg.wait_for("editMessageCaption")
    await relay(bot, edited(update, caption="b", photo=photo("new")))
    [media] = await tg.wait_for("editMessageMedia")
    assert caption.params["caption"] == "b"
    assert '"new"' in media.params["media"] and media.params["message_id"] == str(copy_id)


async def test_sent_message_becomes_internal_and_back(tg, relay, bot, sent):
    update, copy_id = await sent("hello")
    await relay(bot, edited(update, text="! hello"))
    [deleted] = await tg.wait_for("deleteMessage")
    assert (deleted.params["chat_id"], deleted.params["message_id"]) == ("7", str(copy_id))
    await tg.settle()
    await relay(bot, edited(update, text="hello again"))
    await tg.wait_for("copyMessage")
    assert len(tg.calls) == 2


async def test_failed_deletion_is_reported(tg, relay, bot, sent):
    update, _ = await sent("hello")
    tg.fail("deleteMessage", "Bad Request: message can't be deleted")
    await relay(bot, edited(update, text="! hello"))
    [answer] = await tg.wait_for("sendMessage")
    assert answer.params["text"] == "Не удалось удалить сообщение у пользователя"


async def test_internal_comment_edited(tg, relay, bot, sent):
    update, _ = await sent("! note")
    await relay(bot, edited(update, text="! other note"))
    await nothing_happens(tg)
    await relay(bot, edited(update, text="note"))
    [copy] = await tg.wait_for("copyMessage")
    assert copy.params["chat_id"] == "7"


async def test_failed_edit_is_reported_and_not_repeated(tg, relay, bot, sent):
    update, _ = await sent("hello")
    tg.fail("editMessageText", "Bad Request: message can't be edited")
    await relay(bot, edited(update, text="bye"))
    [answer] = await tg.wait_for("sendMessage")
    assert answer.params["text"] == "Не удалось изменить сообщение у пользователя"
    tg.fail("editMessageText", "Bad Request: message is not modified: same")
    await relay(bot, edited(update, text="bye"))
    await tg.settle()
    assert len(tg.of("sendMessage")) == 1 and tg.of("copyMessage") == []


async def test_live_location_and_unknown_messages(tg, relay, bot, sent):
    update, _ = await sent(location={"latitude": 1.0, "longitude": 1.0})
    await relay(bot, edited(update, location={"latitude": 2.0, "longitude": 1.0}))
    await relay(bot, edited(in_topic("written before topics"), text="edit"))
    await relay(bot, edited(in_topic("team", thread=99), text="edit"))
    await nothing_happens(tg)


async def test_edit_waits_for_the_message(tg, relay, bot):
    """The comment must not reach the person because it was edited too early"""
    release = tg.hold("copyMessage")
    update = in_topic("hello")
    await relay(bot, update)
    await relay(bot, edited(update, text="! hello"))
    await tg.settle()
    assert tg.of("deleteMessage") == []
    release.set()
    await tg.wait_for("deleteMessage")


async def test_failed_message_is_sent_after_an_edit(tg, relay, bot, sent):
    tg.fail("copyMessage", "Bad Request: strange")
    update, _ = await sent("hello")
    await relay(bot, edited(update, text="hello!"))
    await tg.wait_for("copyMessage")


async def test_person_to_topic_and_back(tg, relay, bot):
    await asyncio.gather(relay(bot, from_person("hi")), relay(bot, in_topic("hello")))
    copies = await tg.wait_for("copyMessage", count=2)
    assert {call.params["chat_id"] for call in copies} == {str(GROUP_ID), str(PERSON_ID)}
