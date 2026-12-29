"""The HTTP side of the relay server."""
import asyncio
import logging
from uuid import uuid4

import aiohttp
import pytest
from aiogram.client.session import aiohttp as aiogram_session
from aiohttp.test_utils import TestClient, TestServer

from zhugram.models.models import Bot, GroupChat
from server import custom, webhook
from tests.support import stack
from tests.support.updates import group, message, private_chat, user

GROUP_ID = -1001
PERSON_ID = 7
SECRET_TEXT = "my secret message"


def from_person(text="hi", language_code="ru"):
    return message(user(PERSON_ID, language_code=language_code), private_chat(PERSON_ID), text)


@pytest.fixture
async def client(tg, database, redis_client):
    """The server without the helpers of the `relay` fixture; the test may close it earlier"""
    await custom.init_redis()
    client = TestClient(TestServer(stack.relay_app()))
    await client.start_server()
    yield client
    await client.close()
    await custom.close_redis()


async def post(client, bot, **kwargs) -> int:
    """Post to the webhook of the bot as Telegram does"""
    async with client.post(f"/{bot.code}", headers=stack.webhook_headers(bot), **kwargs) as response:
        return response.status


async def test_unknown_language_still_gets_the_second_text(tg, relay, make_bot):
    bot = await make_bot(second_text="Thanks")

    await relay(bot, from_person(language_code="xx-unknown"))

    [answer] = await tg.wait_for("sendMessage")
    assert answer.params["text"] == "Thanks"


@pytest.mark.parametrize("code", ["not-a-uuid", str(uuid4())], ids=["malformed", "unknown"])
async def test_wrong_path_is_not_found(client, code):
    async with client.post(f"/{code}", json=from_person()) as response:
        assert response.status == 404


@pytest.mark.parametrize("headers", [
    {}, {"X-Telegram-Bot-Api-Secret-Token": ""}, {"X-Telegram-Bot-Api-Secret-Token": "wrong"},
    {"X-Telegram-Bot-Api-Secret-Token": "\u00e9"},
], ids=["missing", "empty", "wrong", "not ascii"])
async def test_update_without_the_secret_is_refused(tg, client, make_bot, headers):
    bot = await make_bot(group_id=GROUP_ID)
    update = message(user(100), group(GROUP_ID), migrate_to_chat_id=-1002)

    async with client.post(f"/{bot.code}", json=update, headers=headers) as response:
        assert response.status == 403

    await tg.settle()
    assert tg.calls == []
    assert await GroupChat.exists(chat_id=GROUP_ID)


async def test_secret_of_another_bot_is_refused(tg, client, make_bot):
    bot, other = await make_bot(), await make_bot(token="2000:BBB")

    async with client.post(f"/{bot.code}", json=from_person(), headers=stack.webhook_headers(other)) as response:
        assert response.status == 403

    await tg.settle()
    assert tg.calls == []


@pytest.mark.parametrize("token", ["no colon", "", "abc:def"])
async def test_malformed_token_does_not_break_the_server(tg, client, make_bot, token, caplog):
    broken = await make_bot(token=token)
    healthy = await make_bot(token="2000:BBB")

    assert await post(client, broken, json=from_person()) == 404
    assert "Traceback" not in caplog.text

    assert await post(client, healthy, json=from_person()) == 200
    await tg.wait_for("forwardMessage")


async def test_undecryptable_token_does_not_break_the_server(client, make_bot, caplog):
    bot = await make_bot()
    await Bot.filter(id=bot.id).update(token="not encrypted")

    assert await post(client, bot, json=from_person()) == 404
    assert "Traceback" not in caplog.text


@pytest.mark.parametrize("body", [b"", b"{", b"\xff\xfe\xff", b"[1]", b"[" * 200_000],
                         ids=["empty", "cut", "not text", "not an object", "too deep"])
async def test_unparsable_body_is_a_bad_request(client, make_bot, body, caplog):
    bot = await make_bot()

    assert await post(client, bot, data=body) == 400
    assert "Traceback" not in caplog.text


async def test_invalid_update_is_dropped_without_logging_its_content(tg, client, make_bot, caplog):
    """Any other status would make Telegram send it again and again"""
    bot = await make_bot()
    update = from_person(SECRET_TEXT)
    del update["message"]["chat"]

    assert await post(client, bot, json=update) == 200

    await tg.settle()
    assert tg.calls == []
    assert "invalid" in caplog.text
    assert SECRET_TEXT not in caplog.text


async def test_all_bots_share_one_session(tg, client, make_bot, monkeypatch):
    created = []

    def create(*args, **kwargs):
        created.append(aiohttp.ClientSession(*args, **kwargs))
        return created[-1]

    monkeypatch.setattr(aiogram_session, "ClientSession", create)
    bots = [await make_bot(token=f"{1000 + i}:AAA") for i in range(5)]

    await asyncio.gather(*[post(client, bots[i % 5], json=from_person()) for i in range(20)])

    calls = await tg.wait_for("forwardMessage", count=20)
    assert {call.token for call in calls} == {f"{1000 + i}:AAA" for i in range(5)}
    [session] = created
    assert session.connector.limit == 1000
    assert not session.closed
    await client.close()
    assert session.closed


async def test_busy_bot_does_not_hold_up_others(tg, client, make_bot):
    busy, quiet = await make_bot(), await make_bot(token="2000:BBB")
    release = tg.hold("forwardMessage")

    await asyncio.gather(*[post(client, busy, json=from_person()) for _ in range(25)])
    await tg.wait_for("forwardMessage", count=20)
    await tg.settle()
    assert len(tg.of("forwardMessage")) == 20  # the rest wait for their turn

    assert await post(client, quiet, json=from_person()) == 200
    assert (await tg.wait_for("forwardMessage", count=21))[-1].token == "2000:BBB"

    release.set()
    await tg.wait_for("forwardMessage", count=26)


async def test_connections_to_telegram_are_not_reused(tg, client, make_bot, caplog):
    """Telegram may close an idle connection just when the next message is sent on it. The message would be lost"""
    tg.drops_reused_connections = True
    bot = await make_bot(enable_additional_info=True)

    for text in ("one", "two"):
        assert await post(client, bot, json=from_person(text)) == 200
        await tg.settle()

    assert "ServerDisconnectedError" not in caplog.text
    assert [call.params["text"].split()[0] for call in tg.of("sendMessage")] == ["one", "two"]


async def test_addresses_of_telegram_are_not_kept_for_an_hour(tg, client, make_bot, monkeypatch):
    options = {}
    connector = aiogram_session.TCPConnector

    def create(**kwargs):
        options.update(kwargs)
        return connector(**kwargs)

    monkeypatch.setattr(aiogram_session, "TCPConnector", create)
    another = TestClient(TestServer(stack.relay_app()))  # the session of `client` already exists
    await another.start_server()

    assert await post(another, await make_bot(), json=from_person()) == 200
    await tg.wait_for("forwardMessage")
    await another.close()

    assert options["ttl_dns_cache"] == 10
    assert options["ssl"]  # the options of aiogram stay


async def test_failed_handler_makes_telegram_repeat_the_update(client, make_bot, monkeypatch, caplog):
    bot = await make_bot(group_id=GROUP_ID)
    save = GroupChat.save
    failures = [RuntimeError(SECRET_TEXT)]

    async def fail_once(self, *args, **kwargs):
        if failures:
            raise failures.pop()
        await save(self, *args, **kwargs)

    monkeypatch.setattr(GroupChat, "save", fail_once)
    update = message(user(100), group(GROUP_ID), migrate_to_chat_id=-1002)

    async with client.post(f"/{bot.code}", json=update, headers=stack.webhook_headers(bot)) as response:
        assert response.status == 500
        assert await response.text() == "500: Internal Server Error"
    assert "RuntimeError" in caplog.text
    assert SECRET_TEXT not in caplog.text
    assert "1000:AAA" not in caplog.text

    assert await post(client, bot, json=update) == 200
    assert await GroupChat.exists(chat_id=-1002)


async def test_failed_answer_to_start_is_only_logged(tg, client, make_bot, caplog):
    """aiogram 2 put it in the webhook answer, so Telegram never repeated the update"""
    bot = await make_bot()
    tg.fail("sendMessage", "Forbidden: bot was blocked by the user", code=403)

    assert await post(client, bot, json=from_person("/start")) == 200

    assert "bot was blocked by the user" in caplog.text
    assert len(tg.of("sendMessage")) == 1


async def test_failed_relay_is_logged_without_content(tg, client, make_bot, monkeypatch, caplog):
    async def fail(received, *args):
        raise RuntimeError(received.text)

    monkeypatch.setattr(custom, "handle_user_message", fail)
    bot = await make_bot()

    assert await post(client, bot, json=from_person(SECRET_TEXT)) == 200

    await tg.settle()
    [record] = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert "RuntimeError" in record.getMessage()
    assert SECRET_TEXT not in caplog.text
    assert "1000:AAA" not in caplog.text


@pytest.fixture
def held(monkeypatch):
    """Hold every message of a person until `release` is set"""
    class Held:
        started = asyncio.Event()
        release = asyncio.Event()
        cancelled = False

    handle_user_message = custom.handle_user_message

    async def hold(*args):
        Held.started.set()
        try:
            await Held.release.wait()
        except asyncio.CancelledError:
            Held.cancelled = True
            raise
        await handle_user_message(*args)

    monkeypatch.setattr(custom, "handle_user_message", hold)
    return Held


async def test_answer_does_not_wait_and_cleanup_does(tg, client, make_bot, held):
    bot = await make_bot()

    assert await post(client, bot, json=from_person()) == 200
    await held.started.wait()
    assert tg.calls == []

    closing = asyncio.create_task(client.close())
    await asyncio.sleep(0.1)
    assert not closing.done()
    held.release.set()
    await closing
    assert len(tg.of("forwardMessage")) == 1


async def test_cleanup_does_not_wait_forever(tg, client, make_bot, held, monkeypatch):
    monkeypatch.setattr(webhook, "_FINISH_TIMEOUT", 0.05)
    bot = await make_bot()
    await post(client, bot, json=from_person())
    await held.started.wait()

    await asyncio.wait_for(client.close(), timeout=2)

    assert held.cancelled
