"""What a feedback bot keeps in Redis, and for how long."""
from datetime import timedelta

import pytest

from tests.support.updates import bot_user, group, message, private_chat, user
from tests.support.wait import eventually

GROUP_ID = -1001
PERSON_ID = 7


def from_person(text="hi"):
    return message(user(PERSON_ID), private_chat(PERSON_ID), text)


def from_operator(text, reply_to_id):
    target = message(bot_user(), group(GROUP_ID), "hi")["message"]
    target["message_id"] = reply_to_id
    return message(user(100), group(GROUP_ID), text, reply_to_message=target)


@pytest.fixture
def stored(redis_client):
    """Wait for `key` to appear (or to get the `expected` value), check its lifetime and return its value"""
    async def read(key: str, lifetime: timedelta, expected: str = None) -> str:
        async def value():
            current = redis_client.get(key)
            return current if expected is None or current == expected else None

        result = await eventually(value)
        left = timedelta(milliseconds=redis_client.pttl(key))
        assert lifetime - min(timedelta(minutes=1), lifetime / 2) < left <= lifetime
        return result

    return read


async def test_antiflood_marker_lives_for_a_minute(relay, make_bot, stored):
    bot = await make_bot(enable_antiflood=True)

    await relay(bot, from_person())

    await stored(f"af_{bot.id}_{PERSON_ID}", timedelta(seconds=60))


async def test_last_message_marker_lives_for_3_hours(relay, make_bot, stored):
    bot = await make_bot(second_text="Thanks")

    await relay(bot, from_person())

    await stored(f"lm_{bot.id}_{PERSON_ID}", timedelta(hours=3))


async def test_tag_lives_for_180_days(relay, make_bot, redis_client, stored):
    bot = await make_bot(group_id=GROUP_ID, enable_tags=True)
    redis_client.set(f"{bot.id}_{GROUP_ID}_555", str(PERSON_ID))

    await relay(bot, from_operator("/tag vip", 555))

    assert await stored(f"tag_{bot.id}_{PERSON_ID}", timedelta(days=180)) == "vip"


async def test_edit_mapping_lives_for_180_days(tg, relay, make_bot, redis_client, stored):
    bot = await make_bot(group_id=GROUP_ID)
    redis_client.set(f"{bot.id}_{GROUP_ID}_555", str(PERSON_ID))
    update = from_operator("hello", 555)

    await relay(bot, update)

    [copy] = await tg.wait_for("copyMessage")
    value = await stored(f"em_{bot.id}_{GROUP_ID}_{update['message']['message_id']}", timedelta(days=180))
    assert value == f"{PERSON_ID};{copy.result['message_id']}"


async def test_new_thread_lives_for_180_days(tg, relay, make_bot, stored):
    bot = await make_bot(group_id=GROUP_ID, enable_threads=True, enable_thread_interrupt=True)

    await relay(bot, from_person())

    [first] = await tg.wait_for("forwardMessage")
    value = await stored(f"thread_{bot.id}_{PERSON_ID}", timedelta(days=180))
    assert value == str(first.result["message_id"])


async def test_restarted_thread_lives_for_a_day(tg, relay, make_bot, stored):
    bot = await make_bot(group_id=GROUP_ID, enable_threads=True, enable_thread_interrupt=True)
    await relay(bot, from_person("one"))
    await tg.wait_for("forwardMessage")
    await tg.settle()
    tg.fail("copyMessage", "Bad Request: message to be replied not found")

    await relay(bot, from_person("two"))

    [_, new_first] = await tg.wait_for("forwardMessage", count=2)
    await stored(f"thread_{bot.id}_{PERSON_ID}", timedelta(days=1), expected=str(new_first.result["message_id"]))
