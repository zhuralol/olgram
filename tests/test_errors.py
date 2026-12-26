import pytest
from aiogram.exceptions import (TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramNotFound,
                                TelegramUnauthorizedError)
from aiogram.methods import GetMe

from server.errors import describe, is_chat_not_found, is_message_error, is_person_gone, is_unreachable

MESSAGE_ERRORS = [
    "message is not modified",
    "message to forward not found",
    "message_id_invalid",
    "message to delete not found",
    "message to pin not found",
    "reply message not found",
    "message identifier is not specified",
    "message text is empty",
    "message can't be edited",
    "message can't be deleted",
    "message can't be forwarded",
    "message to edit not found",
    "message is too long",
    "too much messages to send as an album",
    "message with poll to stop not found",
    "message is not a poll",
]


def error(kind: type[TelegramAPIError], description: str) -> TelegramAPIError:
    return kind(method=GetMe(), message=description)


@pytest.mark.parametrize("phrase", MESSAGE_ERRORS)
def test_message_error(phrase):
    assert is_message_error(error(TelegramBadRequest, f"Bad Request: {phrase}"))
    assert is_message_error(error(TelegramBadRequest, f"Bad Request: {phrase.upper()}"))


def test_other_errors_are_not_message_errors():
    assert not is_message_error(error(TelegramBadRequest, "Bad Request: chat not found"))
    assert not is_message_error(error(TelegramForbiddenError, "Forbidden: message can't be edited"))


def test_chat_not_found():
    assert is_chat_not_found(error(TelegramBadRequest, "Bad Request: Chat not found"))
    assert not is_chat_not_found(error(TelegramBadRequest, "Bad Request: message is too long"))
    assert not is_chat_not_found(error(TelegramNotFound, "Not Found: chat not found"))


def test_unreachable():
    assert is_unreachable(error(TelegramUnauthorizedError, "Unauthorized"))
    assert is_unreachable(error(TelegramForbiddenError, "Forbidden: bot was blocked by the user"))
    assert not is_unreachable(error(TelegramBadRequest, "Bad Request: chat not found"))


def test_person_gone():
    assert is_person_gone(error(TelegramBadRequest, "Bad Request: chat not found"))
    assert is_person_gone(error(TelegramForbiddenError, "Forbidden: bot was blocked by the user"))
    assert is_person_gone(error(TelegramForbiddenError, "Forbidden: user is deactivated"))
    assert not is_person_gone(error(TelegramForbiddenError, "Forbidden: bot was kicked from the group chat"))
    assert not is_person_gone(error(TelegramUnauthorizedError, "Unauthorized"))


def test_description_for_the_log():
    assert "chat not found" in describe(error(TelegramBadRequest, "Bad Request: chat not found"))

    quoted = "message of " + "a person"
    try:
        raise ValueError(quoted)
    except ValueError as err:
        text = describe(err)
    assert text.startswith("ValueError\n") and "test_description_for_the_log" in text
    assert quoted not in text
