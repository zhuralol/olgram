"""What a person sees in the chat with the Zhugram bot, read from the recorded calls."""
from __future__ import annotations

import json

from tests.support.fake_telegram import Call, FakeTelegram


def sent_texts(tg: FakeTelegram) -> list[str]:
    """Texts of all new messages. Telegram strips them, and so does this function"""
    return [call.params["text"].strip() for call in tg.of("sendMessage")]


def popups(tg: FakeTelegram) -> list[str]:
    """Texts shown over the chat after a press on a button"""
    return [call.params["text"] for call in tg.of("answerCallbackQuery") if "text" in call.params]


def menu_text(tg: FakeTelegram) -> str:
    """The text of the last menu, either edited in place or sent anew"""
    calls = [call for call in tg.calls if call.method in ("sendmessage", "editmessagetext")]
    return calls[-1].params["text"].strip()


def menu_buttons(tg: FakeTelegram) -> list[list[tuple[str, str]]]:
    """Rows of (text, callback_data) of the last menu"""
    return buttons([call for call in tg.calls if "reply_markup" in call.params][-1])


def buttons(call: Call) -> list[list[tuple[str, str]]]:
    rows = json.loads(call.params["reply_markup"])["inline_keyboard"]
    return [[(button["text"], button["callback_data"]) for button in row] for row in rows]


def is_true(value: str | None) -> bool:
    """Clients write a boolean either as `true` or as `True`"""
    return value is not None and value.lower() == "true"
