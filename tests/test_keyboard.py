"""Inline keyboards and callback data keep the shape they had on aiogram 2."""
import pytest
from aiogram.types import InlineKeyboardButton

from zhugram.utils.callback import MenuCallback, menu_data
from zhugram.utils.keyboard import Keyboard


def btn(text):
    return InlineKeyboardButton(text=text, callback_data=text)


def texts(keyboard):
    return [[button.text for button in row] for row in keyboard.markup().inline_keyboard]


def test_insert_fills_last_row_then_wraps():
    kb = Keyboard(row_width=2)
    for t in "abc":
        kb.insert(btn(t))
    assert texts(kb) == [["a", "b"], ["c"]]


def test_add_starts_a_new_row():
    kb = Keyboard(row_width=2).insert(btn("a")).add(btn("b")).insert(btn("c"))
    assert texts(kb) == [["a"], ["b", "c"]]


def test_add_wraps_at_row_width():
    assert texts(Keyboard().add(*map(btn, "abcd"))) == [["a", "b", "c"], ["d"]]


def test_row_may_be_longer_than_row_width():
    kb = Keyboard(row_width=1).row(btn("a"), btn("b")).insert(btn("c"))
    assert texts(kb) == [["a", "b"], ["c"]]


def test_menu_data_matches_old_format():
    assert menu_data(3, 5, "chat", 12) == "menu:3:5:chat:12"


def test_menu_data_is_parsed_into_strings():
    data = MenuCallback.unpack("menu:3:5:chat:personal")
    assert (data.level, data.bot_id, data.operation, data.chat) == ("3", "5", "chat", "personal")


def test_menu_data_that_telegram_would_reject():
    with pytest.raises(ValueError):
        menu_data(3, 5, "x" * 64, 0)
