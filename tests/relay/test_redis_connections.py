"""The relay waits for Redis: a forwarded message without a saved author cannot be answered."""
import asyncio

import pytest

from server import custom, webhook
from tests.support.updates import message, private_chat, user
from tests.support.wait import eventually


@pytest.fixture
def two_connections(monkeypatch):
    monkeypatch.setattr(custom, "_REDIS_CONNECTIONS", 2, raising=False)


async def _all_authors_are_saved(redis_client, bot, calls):
    async def all_saved():
        if not all(call.result for call in calls):
            return False
        keys = [f"{bot.id}_{call.params['chat_id']}_{call.result['message_id']}" for call in calls]
        authors = redis_client.mget(keys)
        return authors == [call.params["from_chat_id"] for call in calls]

    await eventually(all_saved)


async def test_many_relays_share_few_connections(tg, two_connections, relay, make_bot, redis_client, monkeypatch):
    monkeypatch.setattr(webhook, "_RELAYS_PER_BOT", 1000, raising=False)
    bot = await make_bot()
    people = range(1000, 1150)
    release = tg.hold("forwardMessage")
    await asyncio.gather(*[relay(bot, message(user(id), private_chat(id), "hi")) for id in people])
    calls = await tg.wait_for("forwardMessage", count=len(people))

    release.set()  # now all of them save the author at once

    await _all_authors_are_saved(redis_client, bot, calls)
    assert len(redis_client.client_list()) <= 2 + 1  # and the client of the test
    assert len(calls) == len(people)


async def test_relay_outlasts_a_stall_of_redis(tg, relay, make_bot, redis_client):
    bot = await make_bot()
    release = tg.hold("forwardMessage")
    for id in range(1000, 1010):  # more than there are open connections: new ones are made during the stall
        await relay(bot, message(user(id), private_chat(id), "hi"))
    calls = await tg.wait_for("forwardMessage", count=10)

    redis_client.client_pause(5500, all=True)  # redis-py gives up after 5 seconds by default
    release.set()
    await asyncio.sleep(5.5)

    await _all_authors_are_saved(redis_client, bot, calls)


async def test_close_closes_the_connections(redis_client):
    before = len(redis_client.client_list())
    await custom.init_redis()
    assert len(redis_client.client_list()) == before + 1

    await custom.close_redis()

    async def are_closed():
        return len(redis_client.client_list()) == before

    await eventually(are_closed)
