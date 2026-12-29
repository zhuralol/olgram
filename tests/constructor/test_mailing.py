"""A mailing to everyone who wrote to a feedback bot."""
import pytest

from zhugram.models.models import MailingUser
from tests.support.screen import menu_buttons, popups, sent_texts
from tests.support.stack import dialogs, feed_constructor
from tests.support.updates import callback, message, private_chat, user

OWNER_ID = 100
ZHUGRAM_TOKEN = "999:ZHUGRAM"
BOT_TOKEN = "1000:AAA"


@pytest.fixture
async def bot(make_bot):
    bot = await make_bot(owner_id=OWNER_ID, token=BOT_TOKEN, enable_mailing=True)
    for person_id in (7, 8):
        await MailingUser.create(bot=bot, telegram_id=person_id)
    return bot


async def press(bot, operation, level):
    await feed_constructor(callback(user(OWNER_ID), f"menu:{level}:{bot.id}:{operation}:0"))


async def write(text=None, **extra):
    await feed_constructor(message(user(OWNER_ID), private_chat(OWNER_ID), text, **extra))


def mailed(tg, method):
    """Calls made by the feedback bot, without the preview that Zhugram shows to the owner"""
    return [call for call in tg.of(method) if call.token == BOT_TOKEN]


async def test_text_is_sent_to_everyone(tg, bot):
    await press(bot, "go_mailing", level=2)
    await write("Big news", entities=[{"type": "bold", "offset": 0, "length": 3}])

    [preview, question] = tg.of("sendMessage")
    assert (preview.params["chat_id"], preview.params["text"]) == (str(OWNER_ID), "<b>Big</b> news")
    assert question.params["text"] == "Вы уверены, что хотите разослать это сообщение всем пользователям?"
    assert menu_buttons(tg) == [
        [("<< Отменить рассылку", f"menu:1:{bot.id}:0:0")],
        [("Да, начать рассылку", f"menu:3:{bot.id}:go_go_mailing:0")],
    ]
    assert mailed(tg, "sendMessage") == []  # nothing is sent before the owner confirms

    await press(bot, "go_go_mailing", level=3)

    calls = mailed(tg, "sendMessage")
    assert sorted(call.params["chat_id"] for call in calls) == ["7", "8"]
    assert {call.params["text"] for call in calls} == {"<b>Big</b> news"}
    assert {call.params["parse_mode"].lower() for call in calls} == {"html"}
    assert popups(tg) == ["Рассылка запущена"]
    assert sent_texts(tg)[-1] == "Рассылка завершена, отправлено 2 сообщений"


async def test_person_who_blocked_the_bot_is_forgotten(tg, bot):
    await press(bot, "go_mailing", level=2)
    await write("Big news")
    tg.fail("sendMessage", "Forbidden: bot was blocked by the user", code=403)

    await press(bot, "go_go_mailing", level=3)

    [blocked, delivered] = mailed(tg, "sendMessage")
    [left] = await MailingUser.all()
    assert str(left.telegram_id) == delivered.params["chat_id"] != blocked.params["chat_id"]
    assert sent_texts(tg)[-1] == "Рассылка завершена, отправлено 1 сообщений"


async def test_photo_is_uploaded_once(tg, bot):
    tg.files["incoming"] = b"picture"
    tg.respond("sendPhoto", {"message_id": 1, "date": 1, "chat": private_chat(7), "photo": [
        {"file_id": "small", "file_unique_id": "s", "width": 10, "height": 10},
        {"file_id": "uploaded", "file_unique_id": "u", "width": 90, "height": 90},
    ]})

    await press(bot, "go_mailing", level=2)
    await write(caption="Look", photo=[{"file_id": "thumbnail", "file_unique_id": "t", "width": 10, "height": 10},
                                       {"file_id": "incoming", "file_unique_id": "i", "width": 90, "height": 90}])
    await press(bot, "go_go_mailing", level=3)

    [preview] = [call for call in tg.of("sendPhoto") if call.token == ZHUGRAM_TOKEN]
    assert preview.params["chat_id"] == str(OWNER_ID)
    [first, second] = mailed(tg, "sendPhoto")
    assert first.uploads == {"photo": b"picture"}
    assert (second.uploads, second.params["photo"]) == ({}, "uploaded")
    assert sorted([first.params["chat_id"], second.params["chat_id"]]) == ["7", "8"]
    assert {call.params["caption"] for call in (preview, first, second)} == {"Look"}
    assert sent_texts(tg)[-1] == "Рассылка завершена, отправлено 2 сообщений"


async def test_command_is_taken_as_the_text(tg, bot):
    """The handler of the mailing text is registered before the commands, so /start does not leave the dialog"""
    await press(bot, "go_mailing", level=2)
    await write("/start")

    assert sent_texts(tg) == ["/start", "Вы уверены, что хотите разослать это сообщение всем пользователям?"]

    await press(bot, "go_go_mailing", level=3)
    assert [call.params["text"] for call in mailed(tg, "sendMessage")] == ["/start", "/start"]


async def test_location_is_sent_to_everyone(tg, bot):
    await press(bot, "go_mailing", level=2)
    await write(location={"latitude": 40.5, "longitude": 44.25})
    await press(bot, "go_go_mailing", level=3)

    [preview] = [call for call in tg.of("sendLocation") if call.token == ZHUGRAM_TOKEN]
    calls = mailed(tg, "sendLocation")
    assert sorted(call.params["chat_id"] for call in calls) == ["7", "8"]
    assert {(call.params["latitude"], call.params["longitude"]) for call in [preview, *calls]} == {("40.5", "44.25")}
    assert sent_texts(tg)[-1] == "Рассылка завершена, отправлено 2 сообщений"


async def test_previous_owner_cannot_go_on_with_a_mailing(tg, bot):
    await press(bot, "go_mailing", level=2)
    await bot.delete()

    await write("Big news")

    assert sent_texts(tg) == ["У вас нет прав на этого бота"]


async def test_dialog_does_not_keep_the_file(tg, bot):
    """Anyone can leave the dialog open, and the dialogs live in memory"""
    tg.files["incoming"] = b"picture"
    await press(bot, "go_mailing", level=2)
    await write(document={"file_id": "incoming", "file_unique_id": "i", "file_name": "a.txt"})

    assert b"picture" not in [value for dialog in dialogs() for value in dialog.values()]
    await press(bot, "go_go_mailing", level=3)
    assert mailed(tg, "sendDocument")[0].uploads == {"document": b"picture"}


async def test_file_that_is_gone_is_not_mailed(tg, bot):
    tg.files["incoming"] = b"picture"
    await press(bot, "go_mailing", level=2)
    await write(document={"file_id": "incoming", "file_unique_id": "i", "file_name": "a.txt"})
    tg.fail("getFile", "Bad Request: file is temporarily unavailable")

    await press(bot, "go_go_mailing", level=3)

    assert mailed(tg, "sendDocument") == []
    assert popups(tg)[-1] == "Не удалось загрузить файл (слишком большой размер?)"


async def test_text_after_a_file_is_mailed_without_the_file(tg, bot):
    tg.files["incoming"] = b"picture"
    await press(bot, "go_mailing", level=2)
    await write(document={"file_id": "incoming", "file_unique_id": "i", "file_name": "a.txt"})
    await write("Big news")
    tg.fail("getFile", "Bad Request: file is temporarily unavailable")

    await press(bot, "go_go_mailing", level=3)

    assert [call.params["text"] for call in mailed(tg, "sendMessage")] == ["Big news", "Big news"]
    assert mailed(tg, "sendDocument") == []
