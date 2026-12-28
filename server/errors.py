"""Groups of Telegram errors that aiogram 3 does not tell apart, and how to log errors."""
import logging
import traceback

from aiogram import loggers
from aiogram.exceptions import (ClientDecodeError, TelegramAPIError, TelegramBadRequest, TelegramForbiddenError,
                                TelegramUnauthorizedError)
from pydantic import ValidationError

# Descriptions of the MessageError group of aiogram 2.13
_MESSAGE_ERRORS = (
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
)

# Descriptions of ChatNotFound, BotBlocked and UserDeactivated of aiogram 2.13
_PERSON_GONE = ("chat not found", "bot was blocked by the user", "user is deactivated")


def is_unreachable(err: TelegramAPIError) -> bool:
    """The token is revoked, or the bot is blocked or kicked out"""
    return isinstance(err, (TelegramUnauthorizedError, TelegramForbiddenError))


def is_chat_not_found(err: TelegramAPIError) -> bool:
    return _is_bad_request(err, "chat not found")


def is_person_gone(err: TelegramAPIError) -> bool:
    """This person will not get messages any more. Unlike is_unreachable(), says nothing about the token or groups"""
    description = err.message.lower()
    return (isinstance(err, (TelegramBadRequest, TelegramForbiddenError))
            and any(phrase in description for phrase in _PERSON_GONE))


def is_message_error(err: TelegramAPIError) -> bool:
    """Something is wrong with the message itself: it is gone, too long, cannot be forwarded and so on"""
    return _is_bad_request(err, *_MESSAGE_ERRORS)


# Checked on the real Telegram on 2026-12-28 with docs/superpowers/notes/check_topics.py
def is_thread_missing(err: TelegramAPIError) -> bool:
    """The topic was deleted"""
    return _is_bad_request(err, "message thread not found", "topic_deleted", "topic_id_invalid")


def is_thread_closed(err: TelegramAPIError) -> bool:
    return _is_bad_request(err, "topic_closed")


def is_not_modified(err: TelegramAPIError) -> bool:
    return _is_bad_request(err, "not modified", "not_modified")


def _is_bad_request(err: TelegramAPIError, *phrases: str) -> bool:
    description = err.message.lower()
    return isinstance(err, TelegramBadRequest) and any(phrase in description for phrase in phrases)


def describe(err: Exception) -> str:
    """Text for the log. Other libraries may quote a message or a URL with a token, so only Telegram's text is kept"""
    return _summary(err) if isinstance(err, TelegramAPIError) else f"{_summary(err)}\n{_stack(err)}"


def _summary(err: BaseException) -> str:
    if isinstance(err, TelegramAPIError):
        return str(err)
    if isinstance(err, ClientDecodeError) and isinstance(err.original, ValidationError):
        errors = err.original.errors(include_url=False, include_context=False, include_input=False)
        # Not "msg": it may quote the value
        return f"{type(err).__name__}, {len(errors)} errors, first: {errors[0]['type']} at {errors[0]['loc']}"
    return type(err).__name__


def _stack(err: BaseException | None) -> str:
    return "".join(traceback.format_tb(err.__traceback__)) if err else ""


class _ExceptionTextFilter(logging.Filter):
    """Replaces exceptions in log records with what is safe to log about them"""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_summary(arg) if isinstance(arg, BaseException) else arg for arg in record.args)
        if record.exc_info:
            record.exc_text = _stack(record.exc_info[1])
            record.exc_info = None
        return True


_exception_text_filter = _ExceptionTextFilter()


def hide_exception_texts() -> None:
    """Polling of aiogram logs exceptions in full: one of a getUpdates answer that it cannot decode quotes all of it"""
    for logger in (loggers.dispatcher, loggers.event):
        logger.addFilter(_exception_text_filter)
