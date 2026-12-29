"""Places where a plain port from aiogram 2 to 3 would have changed the behaviour of the Zhugram bot."""
import pytest

from zhugram.commands import bot_actions
from zhugram.models.models import Bot, MailingUser
from tests.support.screen import menu_buttons, popups, sent_texts
from tests.support.stack import feed_constructor
from tests.support.updates import callback, message, private_chat, user

OWNER_ID = 100
BOT_TOKEN = "1000:AAA"
PHOTO = [{"file_id": "incoming", "file_unique_id": "i", "width": 90, "height": 90}]


@pytest.fixture
async def bot(make_bot):
    bot = await make_bot(owner_id=OWNER_ID, token=BOT_TOKEN, enable_mailing=True)
    for person_id in (7, 8):
        await MailingUser.create(bot=bot, telegram_id=person_id)
    return bot


async def press(bot, operation, level, **message_fields):
    update = callback(user(OWNER_ID), f"menu:{level}:{bot.id}:{operation}:0")
    update["callback_query"]["message"].update(message_fields)
    await feed_constructor(update)


async def write(text=None, **extra):
    await feed_constructor(message(user(OWNER_ID), private_chat(OWNER_ID), text, **extra))


def mailed(tg, method):
    return [call for call in tg.of(method) if call.token == BOT_TOKEN]


async def test_command_in_a_caption_is_ignored(tg):
    await write(caption="/start", photo=PHOTO)

    assert tg.calls == []


async def test_dialog_goes_on_after_a_picture(tg, bot):
    await write("/addbot")
    await write(caption="hello", photo=PHOTO)

    assert len(sent_texts(tg)) == 1


async def test_text_is_searched_line_by_line(bot):
    """A command is not taken as the start text, unless a line after it looks like text"""
    await press(bot, "text", level=2)
    await write("/unknown")
    assert (await Bot.get(id=bot.id)).start_text == bot.start_text

    await write("/unknown\nhello")
    assert (await Bot.get(id=bot.id)).start_text == "/unknown\nhello"


async def test_menu_under_an_inaccessible_message_is_sent_anew(tg, bot):
    await press(bot, "0", level=1, date=0)

    [text] = sent_texts(tg)
    assert text.startswith("Управление ботом @test_bot.")
    assert menu_buttons(tg)[0][0] == ("Текст", f"menu:2:{bot.id}:text:0")


async def test_bot_is_deleted_from_an_inaccessible_message(tg, bot):
    await press(bot, "delete_yes", level=3, date=0)

    assert not await Bot.exists(id=bot.id)
    assert popups(tg) == ["Бот удалён"]
    assert len(tg.of("deleteMessage")) == 1


async def test_mailing_is_confirmed_in_reply_to_the_preview(tg, bot):
    await press(bot, "go_mailing", level=2)
    await write("Big news")

    [preview, question] = tg.of("sendMessage")
    assert question.params["reply_to_message_id"] == str(preview.result["message_id"])


async def test_live_photo_is_mailed_as_a_photo(tg, bot):
    tg.files["incoming"] = b"picture"
    tg.respond("sendPhoto", {"message_id": 1, "date": 1, "chat": private_chat(7), "photo": PHOTO})
    video = {"file_id": "v", "file_unique_id": "v", "width": 90, "height": 90, "duration": 1}

    await press(bot, "go_mailing", level=2)
    await write(photo=PHOTO, live_photo=video)
    await press(bot, "go_go_mailing", level=3)

    assert [call.uploads for call in mailed(tg, "sendPhoto")] == [{"photo": b"picture"}, {}]


async def test_file_that_telegram_turned_into_another_type_is_uploaded_again(tg, bot):
    """Its id cannot be used to send a video"""
    tg.files["incoming"] = b"film"
    media = {"file_id": "new", "file_unique_id": "n", "width": 90, "height": 90, "duration": 1}
    tg.respond("sendVideo", {"message_id": 1, "date": 1, "chat": private_chat(7), "animation": media,
                             "document": {"file_id": "new", "file_unique_id": "n"}})

    await press(bot, "go_mailing", level=2)
    await write(video={**media, "file_id": "incoming"})
    await press(bot, "go_go_mailing", level=3)

    assert [call.uploads for call in mailed(tg, "sendVideo")] == [{"video": b"film"}] * 2


async def test_failed_download_does_not_log_the_token(tg, bot, caplog):
    await press(bot, "go_mailing", level=2)
    await write(photo=PHOTO)  # the fake server has no such file

    assert sent_texts(tg) == ["Не удалось загрузить файл (слишком большой размер?)"]
    assert "Error downloading file" in caplog.text
    assert "ZHUGRAM" not in caplog.text


@pytest.mark.parametrize("code, description, left", [
    (400, "Bad Request: chat not found", 1),
    (403, "Forbidden: bot was blocked by the user", 1),
    (403, "Forbidden: user is deactivated", 1),
    (401, "Unauthorized", 2),
    (403, "Forbidden: bot was kicked from the supergroup chat", 2),
    (403, "Forbidden: bot can't initiate conversation with a user", 2),
    (400, "Bad Request: message text is empty", 2),
])
async def test_only_people_who_are_gone_are_forgotten(tg, bot, code, description, left):
    await press(bot, "go_mailing", level=2)
    await write("Big news")
    tg.fail("sendMessage", description, code=code)

    await press(bot, "go_go_mailing", level=3)

    assert await MailingUser.all().count() == left
    assert sent_texts(tg)[-1] == "Рассылка завершена, отправлено 1 сообщений"


async def test_revoked_token_forgets_nobody(tg, bot):
    await press(bot, "go_mailing", level=2)
    await write("Big news")
    tg.fail("sendMessage", "Unauthorized", code=401, times=2)

    await press(bot, "go_go_mailing", level=3)

    assert await MailingUser.all().count() == 2
    assert sent_texts(tg)[-1] == "Рассылка завершена, отправлено 0 сообщений"


async def test_mailing_waits_when_telegram_asks_to(tg, bot, monkeypatch):
    pauses = []

    async def sleep(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(bot_actions, "sleep", sleep)
    await press(bot, "go_mailing", level=2)
    await write("Big news")
    tg.fail("sendMessage", "Too Many Requests: retry after 9", code=429, parameters={"retry_after": 9})

    await press(bot, "go_go_mailing", level=3)

    assert 9 in pauses
    assert len(mailed(tg, "sendMessage")) == 3
    assert sent_texts(tg)[-1] == "Рассылка завершена, отправлено 2 сообщений"
