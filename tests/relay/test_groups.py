"""A feedback bot in groups: joining, leaving, upgrade to a supergroup, inline templates."""
import json

import pytest

from olgram.models.models import Bot, DefaultAnswer, GroupChat
from tests.support.updates import bot_user, group, inline_query, message, user
from tests.support.wait import eventually

GROUP_ID = -1001
OPERATOR = user(100)


async def test_adding_the_bot_links_the_group(relay, make_bot):
    bot = await make_bot()

    await relay(bot, message(OPERATOR, group(GROUP_ID, title="Ops"), new_chat_members=[bot_user()]))

    [chat] = await eventually(lambda: bot.group_chats.all())
    assert (chat.chat_id, chat.name) == (GROUP_ID, "Ops")
    await bot.refresh_from_db()
    assert bot.group_chat_id is None  # the owner still has to choose the group in the menu


async def test_creating_a_group_with_the_bot_links_it(relay, make_bot):
    bot = await make_bot()

    await relay(bot, message(OPERATOR, {"id": -55, "type": "group", "title": "New"}, group_chat_created=True))

    [chat] = await eventually(lambda: bot.group_chats.all())
    assert (chat.chat_id, chat.name) == (-55, "New")
    await bot.refresh_from_db()
    assert bot.group_chat_id is None


async def test_removing_the_bot_unlinks_the_group(relay, make_bot):
    bot = await make_bot(group_id=GROUP_ID)

    await relay(bot, message(OPERATOR, group(GROUP_ID), left_chat_member=bot_user()))

    async def is_unlinked():
        await bot.refresh_from_db()
        return bot.group_chat_id is None

    await eventually(is_unlinked)
    assert await bot.group_chats.all() == []


async def test_upgrade_to_a_supergroup_changes_the_chat_id(relay, make_bot):
    bot = await make_bot(group_id=GROUP_ID)

    await relay(bot, message(OPERATOR, group(GROUP_ID), migrate_to_chat_id=-1002))

    await eventually(lambda: GroupChat.exists(chat_id=-1002))
    assert await GroupChat.all().count() == 1
    assert await (await Bot.get(id=bot.id)).super_chat_id() == -1002


@pytest.mark.parametrize("status, expected", [("member", ["Hello there"]), ("left", [])])
async def test_templates_are_offered_to_group_members_only(tg, relay, make_bot, status, expected):
    bot = await make_bot(group_id=GROUP_ID)
    await DefaultAnswer.create(bot=bot, text="Hello there")
    await DefaultAnswer.create(bot=bot, text="Goodbye")
    tg.respond("getChatMember", {"status": status, "user": user(5)})

    await relay(bot, inline_query(user(5), "hell"))

    [answer] = await tg.wait_for("answerInlineQuery")
    results = json.loads(answer.params["results"])
    assert [item["title"] for item in results] == expected
    assert [item["input_message_content"]["message_text"] for item in results] == expected
    [check] = tg.of("getChatMember")
    assert (check.params["chat_id"], check.params["user_id"]) == (str(GROUP_ID), "5")
