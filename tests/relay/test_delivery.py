"""Every kind of message, in every setup: what reaches the operators, and that they can answer it."""
import pytest

from zhugram.models.models import MailingUser
from tests.support.updates import bot_user, group, message, private_chat, user
from tests.support.wait import eventually

OWNER_ID = 100
PERSON_ID = 7
GROUP_ID = -1001
THREAD_ID = 500  # the first message of the person's thread
INFO = "Сообщение от пользователя Anna K. | @anna | #ID7 | lang: ru"
TOO_LONG = 4093  # from this length on, a text and its addition go in separate messages


def file(**extra):
    return {"file_id": "f1", "file_unique_id": "u1", **extra}


PHOTO = {"photo": [file(width=90, height=90)], "caption": "look"}
CONTENTS = {
    "text": {"text": "hi"},
    "contact": {"contact": {"phone_number": "+100", "first_name": "Ivan"}},
    # Telegram sends an animation as a document too
    "animation": {"animation": file(width=90, height=90, duration=1), "document": file()},
    "audio": {"audio": file(duration=1)},
    "document": {"document": file(file_name="a.pdf")},
    "photo": PHOTO,
    "sticker": {"sticker": file(type="regular", width=90, height=90, is_animated=False, is_video=False)},
    "video": {"video": file(width=90, height=90, duration=1)},
    "voice": {"voice": file(duration=1)},
    "location": {"location": {"latitude": 1.5, "longitude": 2.5}},
}
every_content = pytest.mark.parametrize("content", CONTENTS.values(), ids=CONTENTS)

FORWARD, SEND, COPY = "forwardmessage", "sendmessage", "copymessage"
INFO_ON = {"enable_additional_info": True}
TAGS_ON = {"enable_tags": True}
THREADS_ON = {"enable_threads": True}

# Setup: settings of the bot, tag of the person, and the calls for a text and for anything else.
# A call is (method, text, the message it replies to: "thread" or the index of an earlier call)
SETUPS = {
    "plain": ({}, None, [(FORWARD, None, None)], [(FORWARD, None, None)]),
    "info": (INFO_ON, None,
             [(SEND, f"hi\n\n{INFO}", None)],
             [(SEND, INFO, None), (COPY, None, 0)]),
    "info and tag": ({**INFO_ON, **TAGS_ON}, "vip",
                     [(SEND, f"hi\n\n{INFO} | tag: vip", None)],
                     [(SEND, f"{INFO} | tag: vip", None), (COPY, None, 0)]),
    "tag": (TAGS_ON, "vip",
            [(SEND, "hi\n\nvip", None)],
            [(SEND, "vip", None), (COPY, None, 0)]),
    "thread": (THREADS_ON, None, [(COPY, None, "thread")], [(COPY, None, "thread")]),
    "thread and tag": ({**THREADS_ON, **TAGS_ON}, "vip",
                       [(SEND, "hi\n\nvip", "thread")],
                       [(COPY, None, "thread"), (SEND, "vip", 0)]),
}


def from_person(**content):
    return message(user(PERSON_ID, username="anna"), private_chat(PERSON_ID), **content)


def from_operator(chat, reply_to_id=None, **content):
    if reply_to_id is not None:
        target = message(bot_user(), chat, "hi")["message"]
        content["reply_to_message"] = {**target, "message_id": reply_to_id}
    return message(user(OWNER_ID), chat, **content)


@pytest.fixture
def remembered(redis_client):
    """Wait until the author of every message that the bot put in the operator chat is in Redis"""
    async def check(bot, calls):
        keys = [f"{bot.id}_{call.params['chat_id']}_{call.result['message_id']}" for call in calls]

        async def all_saved():
            return redis_client.mget(keys) == [str(PERSON_ID)] * len(keys)

        await eventually(all_saved)

    return check


# Every content in a group. The private chat goes the same way except for threads, so two contents are enough there
DELIVERIES = [(content, setup, GROUP_ID) for content in CONTENTS for setup in SETUPS]
DELIVERIES += [(content, setup, OWNER_ID) for content in ("text", "photo") for setup in ("plain", "info", "tag")]


@pytest.mark.parametrize("content_type, setup, chat_id", DELIVERIES)
async def test_message_reaches_the_operators(tg, relay, make_bot, redis_client, remembered, content_type, setup,
                                             chat_id):
    content = CONTENTS[content_type]
    settings, tag, calls_for_text, calls_for_others = SETUPS[setup]
    bot = await make_bot(owner_id=OWNER_ID, group_id=chat_id if chat_id < 0 else None, **settings)
    if tag:
        redis_client.set(f"tag_{bot.id}_{PERSON_ID}", tag)
    redis_client.set(f"thread_{bot.id}_{PERSON_ID}", THREAD_ID)
    update = from_person(**content)
    expected = calls_for_text if "text" in content else calls_for_others

    await relay(bot, update)

    await tg.wait_for(expected[-1][0])
    await tg.settle()
    assert [(call.method, call.params.get("text")) for call in tg.calls] == [step[:2] for step in expected]
    for call, (method, _, reply_to) in zip(tg.calls, expected):
        assert call.params["chat_id"] == str(chat_id)
        if method != SEND:
            assert call.params["from_chat_id"] == str(PERSON_ID)
            assert call.params["message_id"] == str(update["message"]["message_id"])
        target = tg.calls[reply_to].result["message_id"] if isinstance(reply_to, int) else reply_to and THREAD_ID
        assert call.params.get("reply_to_message_id") == (str(target) if target else None)
    await remembered(bot, tg.calls)


@every_content
async def test_reply_reaches_the_person(tg, relay, make_bot, redis_client, content):
    bot = await make_bot(group_id=GROUP_ID)
    redis_client.set(f"{bot.id}_{GROUP_ID}_555", str(PERSON_ID))
    update = from_operator(group(GROUP_ID), reply_to_id=555, **content)

    await relay(bot, update)

    await tg.wait_for("copyMessage")
    await tg.settle()
    [copy] = tg.calls
    assert copy.params["chat_id"] == str(PERSON_ID)
    assert copy.params["from_chat_id"] == str(GROUP_ID)
    assert copy.params["message_id"] == str(update["message"]["message_id"])


async def test_owner_answers_a_photo_in_the_private_chat(tg, relay, make_bot, remembered):
    """The whole way in the default setup, with the reply to the copied photo and not to the info line"""
    bot = await make_bot(owner_id=OWNER_ID, enable_additional_info=True)
    await relay(bot, from_person(**PHOTO))
    [photo] = await tg.wait_for("copyMessage")
    await remembered(bot, tg.calls)

    await relay(bot, from_operator(private_chat(OWNER_ID), photo.result["message_id"], text="nice"))

    [_, answer] = await tg.wait_for("copyMessage", count=2)
    assert answer.params["chat_id"] == str(PERSON_ID)


@every_content
async def test_owners_own_message_is_echoed(tg, relay, make_bot, content):
    bot = await make_bot(owner_id=OWNER_ID, second_text="Thanks", enable_mailing=True)

    for _ in range(2):  # unlike other people, the owner gets the second text every time
        await relay(bot, from_operator(private_chat(OWNER_ID), **content))
        await tg.settle()

    assert [(call.method, call.params["chat_id"], call.params.get("text")) for call in tg.calls] == [
        (FORWARD, str(OWNER_ID), None), (SEND, str(OWNER_ID), "Thanks")] * 2
    assert await MailingUser.filter(bot=bot, telegram_id=OWNER_ID).count() == 1


@pytest.mark.parametrize("settings, tag, addition, methods_if_too_long", [
    (INFO_ON, None, INFO, [SEND, COPY]),
    (TAGS_ON, "vip", "vip", [SEND, COPY]),
    ({**THREADS_ON, **TAGS_ON}, "vip", "vip", [COPY, SEND]),
], ids=["info", "tag", "thread and tag"])
@pytest.mark.parametrize("length", [TOO_LONG - 1, TOO_LONG])
async def test_long_text_and_its_addition(tg, relay, make_bot, redis_client, remembered, settings, tag, addition,
                                          methods_if_too_long, length):
    bot = await make_bot(group_id=GROUP_ID, **settings)
    if tag:
        redis_client.set(f"tag_{bot.id}_{PERSON_ID}", tag)
    redis_client.set(f"thread_{bot.id}_{PERSON_ID}", THREAD_ID)
    text = "x" * (length - len(addition))

    await relay(bot, from_person(text=text))

    [sent] = await tg.wait_for("sendMessage")
    await tg.settle()
    if length < TOO_LONG:
        assert [call.method for call in tg.calls] == [SEND]
        assert sent.params["text"] == f"{text}\n\n{addition}"
    else:
        assert [call.method for call in tg.calls] == methods_if_too_long
        assert sent.params["text"] == addition
    await remembered(bot, tg.calls)


async def test_tag_without_text_removes_the_tag(tg, relay, make_bot, redis_client):
    bot = await make_bot(group_id=GROUP_ID, enable_tags=True)
    redis_client.set(f"{bot.id}_{GROUP_ID}_555", str(PERSON_ID))
    redis_client.set(f"tag_{bot.id}_{PERSON_ID}", "vip")

    await relay(bot, from_operator(group(GROUP_ID), 555, text="/tag"))

    [answer] = await tg.wait_for("sendMessage")
    await tg.settle()
    assert (answer.params["chat_id"], answer.params["text"]) == (str(GROUP_ID), "Тег убран")
    assert redis_client.get(f"tag_{bot.id}_{PERSON_ID}") is None
    assert len(tg.calls) == 1


@pytest.mark.parametrize("code, description", [
    (400, "Bad Request: not enough rights to send text messages to the chat"),
    (500, "Internal Server Error"),
])
async def test_other_error_of_telegram_is_logged(tg, relay, make_bot, caplog, code, description):
    bot = await make_bot(second_text="Thanks")
    tg.fail("forwardMessage", description, code=code)

    assert await relay(bot, from_person(text="hi")) == 200

    await tg.wait_for("forwardMessage")
    await tg.settle()
    assert "(exception on forwarding)" in caplog.text
    assert len(tg.calls) == 1  # the person is told nothing
    await bot.refresh_from_db()
    assert bot.incoming_messages_count == 0
