"""Shared by the tests of topics."""
from zhugram.models.models import PersonTopic
from tests.support.updates import bot_user, group, message, private_chat, user

GROUP_ID = -1001
PERSON_ID = 7
THREAD = 33
OPERATOR = user(100, first_name="Olga", last_name="O.")
FORUM = group(GROUP_ID, is_forum=True)
CREATED = {"name": "Anna K.", "icon_color": 0}


def photo(name="a"):
    return [{"file_id": name, "file_unique_id": f"u-{name}", "width": 9, "height": 9}]


def from_person(text=None, person_id=PERSON_ID, **extra):
    return message(user(person_id), private_chat(person_id), text, **extra)


def in_topic(text=None, thread=THREAD, author=OPERATOR, **extra):
    """An operator writes in a topic. Telegram adds the message about its creation as the reply target"""
    created = {"message_id": thread, "date": 1700000000, "from": bot_user(), "chat": FORUM,
               "message_thread_id": thread, "is_topic_message": True, "forum_topic_created": CREATED}
    fields = {"reply_to_message": created, "message_thread_id": thread, "is_topic_message": True, **extra}
    return message(author, FORUM, text, **fields)


def bot_message(message_id, **extra):
    return {**message(bot_user(), FORUM, "hi", **extra)["message"], "message_id": message_id}


async def make_topic(bot, person_id=PERSON_ID, thread=THREAD, **fields):
    return await PersonTopic.create(bot=bot, group_chat=await bot.group_chat, telegram_id=person_id,
                                    thread_id=thread, **fields)
