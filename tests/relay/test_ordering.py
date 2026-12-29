"""What a webhook answer waits for. Telegram sends the next update of a bot only after the answer."""
import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from zhugram.models.models import GroupChat
from server import custom, webhook
from tests.support import stack
from tests.support.updates import bot_user, edited, group, message, private_chat, user
from tests.support.wait import eventually

GROUP_ID = -1001
PERSON_ID = 7


def from_person(text="hi"):
    return message(user(PERSON_ID), private_chat(PERSON_ID), text)


def from_operator(text, chat_id=GROUP_ID):
    """A reply to message 555 of the bot"""
    target = {**message(bot_user(), group(chat_id), "hi")["message"], "message_id": 555}
    return message(user(100), group(chat_id), text, reply_to_message=target)


@pytest.fixture
async def client(tg, database, redis_client):
    """The server without the helpers of the `relay` fixture; the test may close it earlier"""
    await custom.init_redis()
    client = TestClient(TestServer(stack.relay_app()))
    await client.start_server()
    yield client
    await client.close()
    await custom.close_redis()


async def post(client, bot, update) -> int:
    async with client.post(f"/{bot.code}", json=update, headers=stack.webhook_headers(bot)) as response:
        return response.status


@pytest.fixture
async def sent_reply(client, tg, make_bot, redis_client):
    """The bot and an operator's reply that was already copied to the person as message 700"""
    bot = await make_bot(group_id=GROUP_ID)
    update = from_operator("helo")
    redis_client.set(f"{bot.id}_{GROUP_ID}_555", str(PERSON_ID))
    redis_client.set(f"em_{bot.id}_{GROUP_ID}_{update['message']['message_id']}", f"{PERSON_ID};700")
    return bot, update


async def test_migration_is_saved_before_the_answer(client, tg, make_bot, redis_client, monkeypatch):
    bot = await make_bot(group_id=GROUP_ID)
    redis_client.set(f"{bot.id}_-1002_555", str(PERSON_ID))
    save = GroupChat.save

    async def slow_save(self, *args, **kwargs):
        await asyncio.sleep(0.2)
        await save(self, *args, **kwargs)

    monkeypatch.setattr(GroupChat, "save", slow_save)

    assert await post(client, bot, message(user(100), group(GROUP_ID), migrate_to_chat_id=-1002)) == 200
    assert await GroupChat.exists(chat_id=-1002)

    await post(client, bot, from_operator("hello", chat_id=-1002))
    [copy] = await tg.wait_for("copyMessage")
    assert (copy.params["from_chat_id"], copy.params["chat_id"]) == ("-1002", str(PERSON_ID))


async def test_start_is_answered_before_the_webhook_answer(client, tg, make_bot):
    bot = await make_bot()

    await post(client, bot, from_person("/start"))

    assert len(tg.of("sendMessage")) == 1


async def test_edit_is_made_before_the_webhook_answer(client, tg, sent_reply):
    bot, update = sent_reply

    await post(client, bot, edited(update, text="hello"))

    [edit] = tg.of("editMessageText")
    assert edit.params["message_id"] == "700"


async def test_slow_relay_does_not_delay_the_answer(client, tg, make_bot):
    bot = await make_bot()
    release = tg.hold("forwardMessage")

    assert await asyncio.wait_for(post(client, bot, from_person()), timeout=2) == 200
    [forward] = await tg.wait_for("forwardMessage")
    assert forward.result is None  # the fake has not responded yet

    release.set()

    async def is_counted():
        await bot.refresh_from_db()
        return bot.incoming_messages_count

    assert await eventually(is_counted) == 1


async def test_slow_relay_of_an_edited_message_does_not_delay_the_answer(client, tg, make_bot):
    bot = await make_bot()
    release = tg.hold("forwardMessage")

    assert await asyncio.wait_for(post(client, bot, edited(from_person(), text="hello")), timeout=2) == 200

    await tg.wait_for("forwardMessage")
    release.set()


async def test_cleanup_waits_for_a_running_relay(client, tg, make_bot):
    bot = await make_bot(second_text="Thanks")
    release = tg.hold("forwardMessage")
    await post(client, bot, from_person())
    await tg.wait_for("forwardMessage")

    closing = asyncio.create_task(client.close())
    await asyncio.sleep(0.1)
    assert not closing.done()
    release.set()
    await closing

    assert len(tg.of("sendMessage")) == 1  # sent after the forward


async def test_slow_update_is_answered_and_still_completes(client, tg, sent_reply, monkeypatch):
    monkeypatch.setattr(webhook, "_ANSWER_TIMEOUT", 0.05)
    bot, update = sent_reply
    release = tg.hold("editMessageText")

    assert await asyncio.wait_for(post(client, bot, edited(update, text="hello")), timeout=2) == 200
    [edit] = tg.of("editMessageText")
    assert edit.result is None

    release.set()
    await eventually(lambda: _result(edit))


async def test_failure_after_the_answer_is_only_logged(client, make_bot, monkeypatch, caplog):
    monkeypatch.setattr(webhook, "_ANSWER_TIMEOUT", 0.05)
    bot = await make_bot(group_id=GROUP_ID)
    release = asyncio.Event()

    async def fail_later(*args, **kwargs):
        await release.wait()
        raise RuntimeError("late")

    monkeypatch.setattr(GroupChat, "save", fail_later)

    assert await post(client, bot, message(user(100), group(GROUP_ID), migrate_to_chat_id=-1002)) == 200
    release.set()
    await client.close()

    assert "RuntimeError" in caplog.text


async def _result(call):
    return call.result


async def test_cleanup_waits_for_a_relay_started_by_a_slow_update(client, tg, sent_reply, monkeypatch):
    monkeypatch.setattr(webhook, "_ANSWER_TIMEOUT", 0.05)
    bot, update = sent_reply
    release = tg.hold("editMessageText")
    tg.fail("editMessageText", "Bad Request: message to edit not found")  # then the message is relayed anew
    await post(client, bot, edited(update, text="hello"))

    closing = asyncio.create_task(client.close())
    await asyncio.sleep(0.1)
    assert not closing.done()
    assert tg.of("copyMessage") == []
    release.set()
    await closing

    assert len(tg.of("copyMessage")) == 1
