"""A feedback bot in groups: joining, leaving, upgrade to a supergroup, inline templates."""
import json

import pytest

from zhugram.models.models import Bot, DefaultAnswer, GroupChat, User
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
    # Telegram must not show this answer to other people
    assert (answer.params["is_personal"], answer.params["cache_time"]) == ("true", "0")
    [check] = tg.of("getChatMember")
    assert (check.params["chat_id"], check.params["user_id"]) == (str(GROUP_ID), "5")


@pytest.mark.parametrize("is_member", [True, False])
async def test_restricted_person_may_have_left_the_group(tg, relay, make_bot, is_member):
    bot = await make_bot(group_id=GROUP_ID)
    await DefaultAnswer.create(bot=bot, text="Hello there")
    rights = ("can_send_messages", "can_send_audios", "can_send_documents", "can_send_photos", "can_send_videos",
              "can_send_video_notes", "can_send_voice_notes", "can_send_polls", "can_send_other_messages",
              "can_add_web_page_previews", "can_change_info", "can_invite_users", "can_pin_messages",
              "can_manage_topics", "can_edit_tag", "can_react_to_messages")
    tg.respond("getChatMember", {"status": "restricted", "user": user(5), "is_member": is_member, "until_date": 0,
                                 **dict.fromkeys(rights, False)})

    await relay(bot, inline_query(user(5), ""))

    [answer] = await tg.wait_for("answerInlineQuery")
    assert len(json.loads(answer.params["results"])) == int(is_member)


async def test_failed_inline_query_is_not_repeated(tg, relay, make_bot):
    bot = await make_bot(group_id=GROUP_ID)
    tg.fail("getChatMember", "Bad Request: chat not found")

    assert await relay(bot, inline_query(user(5), "")) == 200


async def test_group_update_does_not_restore_the_previous_owner(relay, make_bot, monkeypatch):
    """The bot's record may change while an update is processed"""
    bot = await make_bot()
    new_owner = await User.create(telegram_id=5)
    save = GroupChat.save

    async def change_owner(self, *args, **kwargs):
        await save(self, *args, **kwargs)
        await Bot.filter(id=bot.id).update(owner=new_owner)

    monkeypatch.setattr(GroupChat, "save", change_owner)
    await relay(bot, message(user(5), group(GROUP_ID), new_chat_members=[bot_user()]))

    assert (await Bot.get(id=bot.id)).owner_id == new_owner.id
    assert await bot.group_chats.all().count() == 1
