"""The option that turns topics on. It checks the group first."""
import ast
import gettext
from pathlib import Path

import pytest
from aiogram.types import ChatMemberAdministrator

from zhugram.models.models import PersonTopic
from tests.support.screen import menu_text, popups
from tests.support.stack import feed_constructor
from tests.support.updates import callback, user

GROUP_ID = -1001
CHAT = {"id": GROUP_ID, "type": "supergroup", "title": "Ops", "is_forum": True, "accent_color_id": 0,
        "max_reaction_count": 1, "accepted_gift_types": dict.fromkeys(
            ("unlimited_gifts", "limited_gifts", "unique_gifts", "premium_subscription", "gifts_from_channels"), True)}
RIGHTS = {name: True for name, field in ChatMemberAdministrator.model_fields.items()
          if name.startswith(("can_", "is_")) and field.is_required()}
BOT = {"id": 1000, "is_bot": True, "first_name": "Bot"}
ADMIN = {"status": "administrator", "user": BOT, **RIGHTS, "can_manage_topics": True}

NO_GROUP = "Сначала привяжите бота к группе: меню бота → Чат"
NO_TOPICS = "Включите темы в настройках группы и попробуйте ещё раз"
NO_RIGHTS = "Сделайте бота администратором группы с правом управлять темами"
NO_ACCESS = "Бот не видит эту группу. Добавьте его в группу ещё раз"


async def press(bot):
    await feed_constructor(callback(user(100), f"menu:3:{bot.id}:topics:0"))
    await bot.refresh_from_db()


async def test_turn_on_and_off(tg, make_bot):
    bot = await make_bot(group_id=GROUP_ID)
    tg.respond("getChat", CHAT)
    tg.respond("getChatMember", ADMIN)

    await press(bot)
    assert bot.enable_topics and "Темы: <b>включены</b>" in menu_text(tg)
    await PersonTopic.create(bot=bot, group_chat=await bot.group_chat, telegram_id=7, thread_id=33)

    tg.fail("getChat", "Bad Request: chat not found")  # turning off needs no checks
    await press(bot)
    assert not bot.enable_topics and "Темы: <b>выключены</b>" in menu_text(tg)
    assert await PersonTopic.exists()


@pytest.mark.parametrize("group_id, chat, member, problem", [
    (None, CHAT, ADMIN, NO_GROUP),
    (GROUP_ID, {**CHAT, "is_forum": False}, ADMIN, NO_TOPICS),
    (GROUP_ID, CHAT, {"status": "member", "user": BOT}, NO_RIGHTS),
    (GROUP_ID, CHAT, {**ADMIN, "can_manage_topics": False}, NO_RIGHTS),
    (GROUP_ID, None, ADMIN, NO_ACCESS),
    (GROUP_ID, CHAT, None, NO_ACCESS),
])
async def test_refused(tg, make_bot, group_id, chat, member, problem):
    bot = await make_bot(group_id=group_id)
    for method, answer in (("getChat", chat), ("getChatMember", member)):
        if answer:
            tg.respond(method, answer)
        else:
            tg.fail(method, "Forbidden: bot is not a member of the supergroup chat", code=403)

    await press(bot)

    assert not bot.enable_topics
    assert popups(tg) == [problem]
    assert len(problem) <= 200


@pytest.mark.parametrize("language", ["en", "uk", "zh"])
def test_topic_texts_are_translated(language):
    root = Path(__file__).parents[2]
    translate = gettext.translation("zhugram", root / "locales", [language]).gettext
    texts = {node.args[0].value for name in ("topics", "topic_replies", "operators")
             for node in ast.walk(ast.parse((root / "server" / f"{name}.py").read_text()))
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_"}
    texts |= {NO_GROUP, NO_TOPICS, NO_RIGHTS, NO_ACCESS, "Темы", "Темы: <b>{0}</b>"}
    assert len(texts) > 15
    assert [text for text in texts if translate(text) == text] == []
