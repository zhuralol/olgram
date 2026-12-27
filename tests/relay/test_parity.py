"""Details that a change of the aiogram version could alter. These tests passed on aiogram 2.13 as well."""
import pytest

from olgram.models.models import BotSecondMessage
from tests.support.updates import bot_user, group, message, private_chat, user

GROUP_ID = -1001
PERSON_ID = 7


def from_person(text=None, language_code="ru", **extra):
    return message(user(PERSON_ID, language_code=language_code), private_chat(PERSON_ID), text, **extra)


async def test_live_photo_is_relayed_as_a_photo(tg, relay, make_bot):
    size = {"file_id": "photo-1", "file_unique_id": "u1", "width": 90, "height": 90}
    bot = await make_bot()

    await relay(bot, from_person(photo=[size], live_photo={**size, "duration": 3, "photo": [size]}))

    await tg.wait_for("forwardMessage")


async def test_round_video_is_ignored(tg, relay, make_bot):
    bot = await make_bot()

    assert await relay(bot, from_person(
        video_note={"file_id": "v", "file_unique_id": "v", "length": 100, "duration": 1})) == 200

    await tg.settle()
    assert tg.calls == []


async def test_confirmation_in_a_forum_goes_to_the_general_topic(tg, relay, make_bot, redis_client):
    bot = await make_bot(group_id=GROUP_ID)
    redis_client.set(f"{bot.id}_{GROUP_ID}_555", str(PERSON_ID))
    forum = group(GROUP_ID, is_forum=True)
    target = {**message(bot_user(), forum, "hi")["message"], "message_id": 555}

    await relay(bot, message(user(100), forum, "/ban", reply_to_message=target,
                             message_thread_id=33, is_topic_message=True))

    [answer] = await tg.wait_for("sendMessage")
    assert "message_thread_id" not in answer.params


async def test_second_text_for_a_language_with_a_region(tg, relay, make_bot):
    bot = await make_bot(second_text="Thanks")
    await BotSecondMessage.create(bot=bot, locale="pt_BR", text="Obrigado")

    await relay(bot, from_person("hi", language_code="pt-br"))

    [answer] = await tg.wait_for("sendMessage")
    assert answer.params["text"] == "Obrigado"


async def test_reply_with_forwarded_channel_post_without_a_saved_author(tg, relay, make_bot):
    bot = await make_bot(group_id=GROUP_ID)
    channel = {"id": -1005, "type": "channel", "title": "News"}
    target = message(bot_user(), group(GROUP_ID), "post", forward_from_chat=channel, forward_date=1700000000)

    await relay(bot, message(user(100), group(GROUP_ID), "hello", reply_to_message=target["message"]))

    [copy] = await tg.wait_for("copyMessage")
    assert copy.params["chat_id"] == "-1005"


@pytest.mark.parametrize("body", [{"purchased_something_new": {"id": 1}}, {"my_chat_member": None}])
@pytest.mark.filterwarnings("ignore:Detected unknown update type")
async def test_unknown_update_is_accepted(tg, relay, make_bot, body):
    bot = await make_bot()

    assert await relay(bot, {"update_id": 1, **body}) == 200

    await tg.settle()
    assert tg.calls == []
