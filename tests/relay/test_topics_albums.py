"""Albums of operators in topics: one internal part makes the whole album internal."""
import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from server import albums
from tests.relay.topics_support import FORUM, GROUP_ID, OPERATOR, THREAD, bot_message, in_topic, make_topic, photo
from tests.support import stack
from tests.support.updates import edited, message


@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    monkeypatch.setattr(albums, "WAIT_SECONDS", 0.2)


@pytest.fixture
async def bot(make_bot):
    bot = await make_bot(group_id=GROUP_ID, enable_topics=True)
    await make_topic(bot)
    return bot


def album(*captions, make=in_topic):
    return [make(photo=photo(f"p{i}"), media_group_id="g", **({"caption": text} if text else {}))
            for i, text in enumerate(captions)]


def ids(updates):
    return [update["message"]["message_id"] for update in updates]


@pytest.fixture
def post(tg, relay, bot):
    async def send(updates):
        for update in updates:
            assert await relay(bot, update) == 200
        await asyncio.sleep(0.3)
        await tg.settle()
        calls = list(tg.calls)
        tg.calls.clear()
        return calls
    return send


async def test_album_is_sent_as_one(post):
    parts = album("a", None, None)
    [call] = await post(parts[::-1])
    assert call.method == "copymessages"
    assert json.loads(call.params["message_ids"]) == ids(parts)
    assert call.params["chat_id"] == "7"


@pytest.mark.parametrize("captions", [("! a", None, None), (None, None, "! a"), ("a", "! b", None)])
async def test_internal_album(post, captions):
    assert await post(album(*captions)) == []


async def test_album_in_general(post, bot, redis_client):
    redis_client.set(f"{bot.id}_{GROUP_ID}_900", "8")

    def make(**extra):
        return message(OPERATOR, FORUM, reply_to_message=bot_message(900), **extra)
    [call] = await post(album("a", None, make=make))
    assert (call.method, call.params["chat_id"]) == ("copymessages", "8")


async def test_album_without_a_person(post):
    def make(**extra):
        return in_topic(thread=99, **extra)
    assert await post(album("a", None, make=make)) == []


async def test_parts_on_two_servers(tg, relay, bot):
    async with TestClient(TestServer(stack.relay_app())) as second:
        async def on_second(update):
            async with second.post(f"/{bot.code}", json=update, headers=stack.webhook_headers(bot)) as response:
                assert response.status == 200
        parts = album("a", None, None, None)
        await asyncio.gather(relay(bot, parts[0]), on_second(parts[1]), relay(bot, parts[2]), on_second(parts[3]))
        [call] = await tg.wait_for("copyMessages")
        await asyncio.sleep(0.3)
        await tg.settle()
        assert json.loads(call.params["message_ids"]) == ids(parts)
        assert len(tg.calls) == 1


@pytest.mark.parametrize("early, late, method, text", [
    ("a", None, "copymessage", None),
    ("a", "! late", "sendmessage", "Комментарий пришёл позже альбома: остальные файлы уже отправлены"),
    ("! a", None, None, None),
])
async def test_late_part(post, early, late, method, text):
    parts = album(early, None, late)
    await post(parts[:2])
    calls = await post(parts[2:])
    assert [call.method for call in calls] == ([method] if method else [])
    if text:
        assert calls[0].params["text"] == text


async def test_part_of_the_album_is_lost(tg, post):
    tg.respond("copyMessages", [{"message_id": 1}])
    _, answer = await post(album("a", None))
    assert answer.params["text"] == "Часть альбома не удалось отправить"
    assert answer.params["message_thread_id"] == str(THREAD)


async def test_failed_album_is_sent_after_an_edit(tg, post):
    parts = album("a", None)
    tg.fail("copyMessages", "Forbidden: bot was blocked by the user", code=403)
    _, answer = await post(parts)
    assert "Невозможно переслать" in answer.params["text"]
    [call] = await post([edited(parts[0], caption="b")])
    assert json.loads(call.params["message_ids"]) == ids(parts)


async def test_edited_caption(tg, post):
    parts = album("a", None)
    [sent] = await post(parts)
    [call] = await post([edited(parts[0], caption="b")])
    assert (call.method, call.params["caption"]) == ("editmessagecaption", "b")
    assert call.params["message_id"] == str(sent.result[0]["message_id"])


async def test_sent_album_becomes_internal_and_back(post):
    parts = album("a", None)
    [sent] = await post(parts)
    [deleted] = await post([edited(parts[0], caption="! a")])
    assert deleted.method == "deletemessages"
    assert json.loads(deleted.params["message_ids"]) == [copy["message_id"] for copy in sent.result]
    [again] = await post([edited(parts[0], caption="a")])
    assert again.method == "copymessages"


async def test_internal_album_edited(post):
    parts = album("! a", "! b")
    await post(parts)
    assert await post([edited(parts[0], caption="a")]) == []  # the other caption still makes it internal
    [call] = await post([edited(parts[1], caption="b")])
    assert json.loads(call.params["message_ids"]) == ids(parts)


async def test_edit_while_the_parts_are_gathered(post):
    parts = album("a", None)
    assert await post([*parts, edited(parts[0], caption="! a")]) == []


async def test_edit_while_the_album_is_being_sent(tg, relay, bot):
    release = tg.hold("copyMessages")
    parts = album("a", None)
    for part in parts:
        await relay(bot, part)
    await tg.wait_for("copyMessages")
    await relay(bot, edited(parts[0], caption="! a"))
    await tg.settle()
    assert tg.of("deleteMessages") == []
    release.set()
    await tg.wait_for("deleteMessages")
