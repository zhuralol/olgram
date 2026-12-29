"""Builders of Telegram updates, as plain dictionaries."""
from __future__ import annotations

import itertools
import time

_ids = itertools.count(1)


def user(id: int, first_name="Anna", last_name="K.", username=None, language_code="ru") -> dict:
    fields = {"id": id, "is_bot": False, "first_name": first_name, "last_name": last_name, "username": username,
              "language_code": language_code}
    return {key: value for key, value in fields.items() if value is not None}


def bot_user(token: str = "1000:AAA") -> dict:
    return {"id": int(token.split(":")[0]), "is_bot": True, "first_name": "Bot", "username": "test_bot"}


def private_chat(id: int) -> dict:
    return {"id": id, "type": "private", "first_name": "Anna", "last_name": "K."}


def group(id: int = -1001, title="Ops", is_forum=False) -> dict:
    chat = {"id": id, "type": "supergroup", "title": title}
    if is_forum:
        chat["is_forum"] = True
    return chat


def message(from_user: dict, chat: dict, text: str | None = None, **extra) -> dict:
    """A full update with unique ids; `extra` is added to the message"""
    body = {"message_id": next(_ids), "date": int(time.time()), "from": from_user, "chat": chat, **extra}
    if text is not None:
        body["text"] = text
    return {"update_id": next(_ids), "message": body}


def edited(update: dict, **changes) -> dict:
    """The same message after an edit"""
    return {"update_id": next(_ids),
            "edited_message": {**update["message"], "edit_date": int(time.time()), **changes}}


def callback(from_user: dict, data: str) -> dict:
    """A press on an inline button under a message of the Zhugram bot"""
    menu = message(bot_user("999:ZHUGRAM"), private_chat(from_user["id"]), "menu")["message"]
    return {"update_id": next(_ids),
            "callback_query": {"id": str(next(_ids)), "from": from_user, "message": menu, "data": data,
                               "chat_instance": "1"}}


def inline_query(from_user: dict, query: str) -> dict:
    return {"update_id": next(_ids),
            "inline_query": {"id": str(next(_ids)), "from": from_user, "query": query, "offset": ""}}
