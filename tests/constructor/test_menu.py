"""Buttons under the messages of the Olgram bot.

Callback data is written out in full: buttons sent by earlier versions stay in chats and must keep working.
"""
import pytest

from olgram.models.models import Bot, BotSecondMessage, BotStartMessage, DefaultAnswer, GroupChat, Promo, User
from tests.support.screen import is_true, menu_buttons, menu_text, popups, sent_texts
from tests.support.stack import feed_constructor
from tests.support.updates import callback, message, private_chat, user

OWNER_ID = 100
DEFAULT_START_TEXT = "Здравствуйте!\nНапишите ваш вопрос и мы ответим вам в ближайшее время."


@pytest.fixture
async def bot(make_bot):
    return await make_bot(owner_id=OWNER_ID)


async def press(data, person_id=OWNER_ID):
    await feed_constructor(callback(user(person_id), data))


async def write(text, **extra):
    await feed_constructor(message(user(OWNER_ID), private_chat(OWNER_ID), text, **extra))


def switches(bot):
    return {name: getattr(bot, name) for name in bot._meta.fields_map if name.startswith("enable_")}


async def test_bots_list(tg, make_bot):
    bots = [await make_bot(owner_id=OWNER_ID, token=f"{number}:AAA", name=f"bot_{number}") for number in (1, 2, 3)]
    await make_bot(owner_id=5, token="4:AAA", name="not_mine")
    first, second, third = [bot.id for bot in bots]
    rows = [
        [("@bot_1", f"menu:1:{first}:0:0"), ("@bot_2", f"menu:1:{second}:0:0")],
        [("@bot_3", f"menu:1:{third}:0:0")],
    ]

    await write("/mybots")
    assert sent_texts(tg) == ["Ваши боты"]
    assert menu_buttons(tg) == rows

    await press("menu:0:0:0:0")
    assert [call.params["text"] for call in tg.of("editMessageText")] == ["Ваши боты"]
    assert menu_buttons(tg) == rows


@pytest.mark.parametrize("enable_mailing", [False, True])
async def test_bot_menu(tg, make_bot, enable_mailing):
    bot = await make_bot(owner_id=OWNER_ID, enable_mailing=enable_mailing)

    await press(f"menu:1:{bot.id}:0:0")

    assert menu_text(tg).startswith("Управление ботом @test_bot.")
    rows = [
        [("Текст", f"menu:2:{bot.id}:text:0"), ("Чат", f"menu:2:{bot.id}:chat:0")],
        [("Удалить бот", f"menu:2:{bot.id}:delete:0"), ("Статистика", f"menu:2:{bot.id}:stat:0")],
        [("<< Назад", "menu:0:0:0:0"), ("Опции", f"menu:2:{bot.id}:settings:0")],
    ]
    if enable_mailing:
        rows.append([("Рассылка", f"menu:2:{bot.id}:go_mailing:0")])
    assert menu_buttons(tg) == rows


@pytest.mark.parametrize("is_promo", [False, True])
async def test_options(tg, bot, is_promo):
    if is_promo:
        await Promo.create(owner=await bot.owner)

    await press(f"menu:2:{bot.id}:settings:0")

    assert "Потоки сообщений</a>: <b>выключены</b>" in menu_text(tg)
    assert ("Olgram подпись: <b>включена</b>" in menu_text(tg)) == is_promo
    back = ("<< Назад", f"menu:1:{bot.id}:0:0")
    assert menu_buttons(tg) == [
        [("Потоки сообщений", f"menu:3:{bot.id}:threads:0"),
         ("Данные пользователя", f"menu:3:{bot.id}:additional_info:0")],
        [("Антифлуд", f"menu:3:{bot.id}:antiflood:0"),
         ("Автоответчик всегда", f"menu:3:{bot.id}:always_second_message:0")],
        [("Рассылка", f"menu:3:{bot.id}:mailing:0"),
         ("Прерывать поток", f"menu:3:{bot.id}:thread_interrupt:0")],
        *([[("Теги", f"menu:3:{bot.id}:tags:0"), ("Olgram подпись", f"menu:3:{bot.id}:olgram_text:0")], [back]]
          if is_promo else [[("Теги", f"menu:3:{bot.id}:tags:0"), back]]),
    ]


async def test_menu_that_cannot_be_edited_is_sent_anew(tg, bot):
    tg.fail("editMessageText", "Bad Request: message can't be edited")

    await press(f"menu:1:{bot.id}:0:0")

    [text] = sent_texts(tg)
    assert text.startswith("Управление ботом @test_bot.")
    assert menu_buttons(tg)[0][0] == ("Текст", f"menu:2:{bot.id}:text:0")


@pytest.mark.parametrize("button", ["menu:1:{id}:0:0", "menu:2:{id}:settings:0", "menu:3:{id}:threads:0",
                                    "menu:3:{id}:delete_yes:0"])
async def test_someone_elses_bot(tg, bot, button):
    await press(button.format(id=bot.id), person_id=5)

    [answer] = tg.of("answerCallbackQuery")
    assert answer.params["text"] == "У вас нет прав на этого бота"
    assert is_true(answer.params["show_alert"])
    assert [call.method for call in tg.calls] == ["answercallbackquery"]
    assert switches(await Bot.get(id=bot.id)) == switches(bot)


@pytest.mark.parametrize("operation, field, title", [
    ("threads", "enable_threads", "Потоки сообщений</a>: <b>включены</b>"),
    ("additional_info", "enable_additional_info", "Данные пользователя</a>: <b>включены</b>"),
    ("always_second_message", "enable_always_second_message", "Автоответчик всегда</a>: <b>включён</b>"),
    ("thread_interrupt", "enable_thread_interrupt", "Прерывать поток</a>: <b>нет</b>"),
    ("antiflood", "enable_antiflood", "Антифлуд</a>: <b>включен</b>"),
    ("mailing", "enable_mailing", "Рассылка</a>: <b>включена</b>"),
    ("tags", "enable_tags", "Теги: <b>включены</b>"),
])
async def test_option_is_switched(tg, bot, operation, field, title):
    before = switches(bot)

    await press(f"menu:3:{bot.id}:{operation}:0")
    assert switches(await Bot.get(id=bot.id)) == {**before, field: not before[field]}
    assert title in menu_text(tg)  # the options stay open and show the new value

    await press(f"menu:3:{bot.id}:{operation}:0")
    assert switches(await Bot.get(id=bot.id)) == before


@pytest.mark.parametrize("is_promo", [False, True])
async def test_olgram_text_is_switched_for_promo_users_only(bot, is_promo):
    if is_promo:
        await Promo.create(owner=await bot.owner)

    await press(f"menu:3:{bot.id}:olgram_text:0")

    assert switches(await Bot.get(id=bot.id)) == {**switches(bot), "enable_olgram_text": not is_promo}


def language_rows(bot, prefix, all_languages="🟢 [все языки]", english="English 🇺🇸"):
    return [
        [(all_languages, f"menu:3:{bot.id}:{prefix}_none:0"), (english, f"menu:3:{bot.id}:{prefix}_en:0")],
        [("Русский 🇷🇺", f"menu:3:{bot.id}:{prefix}_ru:0"), ("Український 🇺🇦", f"menu:3:{bot.id}:{prefix}_uk:0")],
        [("Türkçe 🇹🇷", f"menu:3:{bot.id}:{prefix}_tr:0"), ("հայերեն 🇦🇲", f"menu:3:{bot.id}:{prefix}_hy:0")],
        [("ქართული ენა 🇬🇪", f"menu:3:{bot.id}:{prefix}_ka:0")],
    ]


async def test_start_text_menu(tg, bot):
    top = [
        [("<< Завершить редактирование", f"menu:1:{bot.id}:0:0"), ("Автоответчик", f"menu:3:{bot.id}:next_text:0")],
        [("Сбросить текст", f"menu:3:{bot.id}:reset_text:0")],
    ]
    await BotStartMessage.create(bot=bot, locale="en", text="Hello")

    await press(f"menu:2:{bot.id}:text:0")
    assert f"<pre>{bot.start_text}</pre>" in menu_text(tg)
    assert menu_buttons(tg) == top + language_rows(bot, "slang", english="✔️ English 🇺🇸")

    await press(f"menu:3:{bot.id}:slang_en:0")
    assert "Текущий текст (для языка English 🇺🇸):\n<pre>Hello</pre>" in menu_text(tg)
    assert menu_buttons(tg) == top + language_rows(bot, "slang", "[все языки]", "🟢 English 🇺🇸")


async def test_second_text_menu(tg, bot):
    top = [
        [("<< Завершить редактирование", f"menu:1:{bot.id}:0:0"), ("Предыдущий текст", f"menu:2:{bot.id}:text:0")],
        [("Шаблоны ответов...", f"menu:3:{bot.id}:templates:0"),
         ("Сбросить текст", f"menu:3:{bot.id}:reset_second_text:0")],
    ]
    await BotSecondMessage.create(bot=bot, locale="en", text="Wait")

    await press(f"menu:3:{bot.id}:next_text:0")
    assert "<pre>отключено</pre>" in menu_text(tg)
    assert menu_buttons(tg) == top + language_rows(bot, "alang", english="✔️ English 🇺🇸")

    await press(f"menu:3:{bot.id}:alang_en:0")
    assert "Текущий текст (для языка English 🇺🇸):\n<pre>Wait</pre>" in menu_text(tg)
    assert menu_buttons(tg) == top + language_rows(bot, "alang", "[все языки]", "🟢 English 🇺🇸")


async def test_start_text_is_changed_and_reset(tg, bot):
    await press(f"menu:2:{bot.id}:text:0")
    await write("Hi there", entities=[{"type": "bold", "offset": 0, "length": 2}])

    await bot.refresh_from_db()
    assert bot.start_text == "<b>Hi</b> there"
    assert "<pre><b>Hi</b> there</pre>" in sent_texts(tg)[-1]

    await press(f"menu:3:{bot.id}:reset_text:0")
    await bot.refresh_from_db()
    assert bot.start_text.strip() == DEFAULT_START_TEXT
    assert "Текст сброшен" in popups(tg)


async def test_start_text_for_a_language(bot):
    await press(f"menu:2:{bot.id}:text:0")
    await press(f"menu:3:{bot.id}:slang_en:0")
    await write("Hi")
    await write("Hello")  # replaces the first one

    assert await BotStartMessage.all().values_list("locale", "text") == [("en", "Hello")]
    assert (await Bot.get(id=bot.id)).start_text == bot.start_text

    await BotStartMessage.create(bot=bot, locale="uk", text="Вітаю")
    await press(f"menu:3:{bot.id}:reset_text:0")
    assert await BotStartMessage.all().values_list("locale", "text") == [("uk", "Вітаю")]


async def test_reset_of_the_common_start_text_removes_all_languages(bot):
    await BotStartMessage.create(bot=bot, locale="en", text="Hello")

    await press(f"menu:2:{bot.id}:text:0")
    await press(f"menu:3:{bot.id}:reset_text:0")

    assert not await BotStartMessage.exists()


async def test_second_text_is_changed_and_reset(tg, bot):
    await press(f"menu:3:{bot.id}:next_text:0")
    await write("Please wait", entities=[{"type": "bold", "offset": 0, "length": 6}])

    await bot.refresh_from_db()
    assert bot.second_text == "<b>Please</b> wait"
    assert "<pre><b>Please</b> wait</pre>" in sent_texts(tg)[-1]

    await BotSecondMessage.create(bot=bot, locale="en", text="Wait")
    await press(f"menu:3:{bot.id}:reset_second_text:0")
    await bot.refresh_from_db()
    assert bot.second_text is None
    assert not await BotSecondMessage.exists()
    assert "Текст сброшен" in popups(tg)


async def test_second_text_for_a_language(bot):
    """The first text for a language also becomes the common one, and a reset for the language keeps it there"""
    await press(f"menu:3:{bot.id}:next_text:0")
    await press(f"menu:3:{bot.id}:alang_en:0")
    await write("Wait")
    await write("Please wait")

    assert await BotSecondMessage.all().values_list("locale", "text") == [("en", "Please wait")]
    assert (await Bot.get(id=bot.id)).second_text == "Wait"

    await press(f"menu:3:{bot.id}:reset_second_text:0")
    assert not await BotSecondMessage.exists()
    assert (await Bot.get(id=bot.id)).second_text == "Wait"


async def test_templates(tg, bot):
    await press(f"menu:3:{bot.id}:templates:0")
    assert "(нет шаблонов)" in menu_text(tg)
    assert menu_buttons(tg) == [[("<< Завершить редактирование", f"menu:1:{bot.id}:0:0")]]

    await write("Ready")
    await write("Not yet")
    assert "0. Ready\n1. Not yet" in sent_texts(tg)[-1]

    await write("Ready")
    assert "Такой текст уже есть в списке шаблонов" in sent_texts(tg)
    assert await DefaultAnswer.all().count() == 2

    await write("0")
    assert await DefaultAnswer.all().values_list("text", flat=True) == ["Not yet"]
    assert "0. Not yet" in sent_texts(tg)[-1]


async def test_choosing_a_chat(tg, bot):
    ops = await GroupChat.create(chat_id=-1001, name="Ops")
    await bot.group_chats.add(ops)

    await press(f"menu:2:{bot.id}:chat:0")
    assert menu_buttons(tg) == [
        [("Ops", f"menu:3:{bot.id}:chat:{ops.id}"), ("Личные сообщения", f"menu:3:{bot.id}:chat:personal")],
        [("❗️ Выйти из всех чатов", f"menu:3:{bot.id}:chat:leave"), ("<< Назад", f"menu:1:{bot.id}:0:0")],
    ]

    await press(f"menu:3:{bot.id}:chat:{ops.id}")
    assert await (await Bot.get(id=bot.id)).super_chat_id() == -1001
    assert popups(tg)[-1] == "Выбран чат Ops"

    await press(f"menu:3:{bot.id}:chat:personal")
    assert await (await Bot.get(id=bot.id)).super_chat_id() == OWNER_ID
    assert popups(tg)[-1] == "Выбран личный чат"


async def test_chat_of_another_bot_cannot_be_chosen(tg, bot, make_bot):
    other = await make_bot(owner_id=5, group_id=-1002, token="1001:AAA")

    await press(f"menu:3:{bot.id}:chat:{other.group_chat_id}")

    assert popups(tg) == ["Нельзя привязать бота к этому чату"]
    assert (await Bot.get(id=bot.id)).group_chat_id is None


async def test_leaving_all_chats(tg, make_bot):
    bot = await make_bot(owner_id=OWNER_ID, group_id=-1001)
    await bot.group_chats.add(await GroupChat.create(chat_id=-1002, name="Sales"))

    await press(f"menu:3:{bot.id}:chat:leave")

    calls = tg.of("leaveChat")
    assert sorted(call.params["chat_id"] for call in calls) == ["-1001", "-1002"]
    assert {call.token for call in calls} == {"1000:AAA"}
    assert await bot.group_chats.all() == []
    assert (await Bot.get(id=bot.id)).group_chat_id is None
    assert popups(tg) == ["Бот вышел из чатов"]


async def test_leaving_all_chats_does_not_touch_other_bots(tg, make_bot):
    bot = await make_bot(owner_id=OWNER_ID, group_id=-1001)
    other = await make_bot(owner_id=5, group_id=-1001, token="1001:AAA")

    await press(f"menu:3:{bot.id}:chat:leave")

    assert await bot.group_chats.all() == []
    other = await Bot.get(id=other.id)
    assert await other.super_chat_id() == -1001
    assert [chat.chat_id for chat in await other.group_chats.all()] == [-1001]
    assert {call.token for call in tg.of("leaveChat")} == {"1000:AAA"}


@pytest.mark.parametrize("is_token_revoked", [False, True])
async def test_deleting_a_bot(tg, bot, is_token_revoked):
    await press(f"menu:2:{bot.id}:delete:0")
    assert menu_buttons(tg) == [
        [("Да, удалить бот", f"menu:3:{bot.id}:delete_yes:0"), ("<< Назад", f"menu:1:{bot.id}:0:0")],
    ]
    if is_token_revoked:
        tg.fail("deleteWebhook", "Unauthorized", code=401)

    await press(f"menu:3:{bot.id}:delete_yes:0")

    [call] = tg.of("deleteWebhook")
    assert call.token == "1000:AAA"
    assert not await Bot.exists(id=bot.id)
    assert popups(tg) == ["Бот удалён"]
    assert len(tg.of("deleteMessage")) == 1


@pytest.mark.parametrize("operation, text", [("2:{}:text", "New"), ("3:{}:next_text", "New"),
                                             ("3:{}:templates", "New"), ("3:{}:templates", "0")])
@pytest.mark.parametrize("is_deleted", [False, True])
async def test_previous_owner_cannot_go_on_editing(tg, bot, operation, text, is_deleted):
    await DefaultAnswer.create(bot=bot, text="Ready")
    await press(f"menu:{operation.format(bot.id)}:0")
    if is_deleted:
        await bot.delete()
    else:
        await Bot.filter(id=bot.id).update(owner=await User.create(telegram_id=5))
    before = await Bot.all().values(), await DefaultAnswer.all().values()

    await write(text)
    await write(text)

    assert sent_texts(tg) == ["У вас нет прав на этого бота"]  # once: the dialog is over
    assert (await Bot.all().values(), await DefaultAnswer.all().values()) == before


async def test_menu_does_not_restore_the_previous_owner(tg, bot, monkeypatch):
    new_owner = await User.create(telegram_id=5)
    save = Bot.save

    async def change_owner(self, *args, **kwargs):
        await Bot.filter(id=bot.id).update(owner=new_owner)
        await save(self, *args, **kwargs)

    monkeypatch.setattr(Bot, "save", change_owner)
    for chat in ("personal", "leave"):
        await press(f"menu:3:{bot.id}:chat:{chat}")
        assert (await Bot.get(id=bot.id)).owner_id == new_owner.id
        await Bot.filter(id=bot.id).update(owner=await User.get(telegram_id=OWNER_ID))


async def test_chats_with_the_same_name_are_told_apart(tg, bot):
    for chat_id, name in ((-1001, "Ops"), (-1002, "ops "), (-1003, "Sales")):
        await bot.group_chats.add(await GroupChat.create(chat_id=chat_id, name=name))

    await press(f"menu:2:{bot.id}:chat:0")

    names = [text for row in menu_buttons(tg) for text, data in row]
    assert sorted(names[:3]) == ["Ops (-1001)", "Sales", "ops  (-1002)"]


async def test_too_many_chats_do_not_break_the_menu(tg, make_bot):
    bot = await make_bot(owner_id=OWNER_ID, group_id=-1)
    for number in range(2, 60):
        await bot.group_chats.add(await GroupChat.create(chat_id=-number, name=f"Chat {number}"))

    await press(f"menu:2:{bot.id}:chat:0")

    names = [text for row in menu_buttons(tg) for text, data in row]
    assert len(names) == 50 + 3
    assert names[:2] == ["Ops", "Chat 59"]  # the chosen one, then the newest
