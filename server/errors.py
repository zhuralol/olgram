"""Groups of Telegram errors that aiogram 3 does not tell apart."""
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramUnauthorizedError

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


def is_unreachable(err: TelegramAPIError) -> bool:
    """The token is revoked, or the bot is blocked or kicked out"""
    return isinstance(err, (TelegramUnauthorizedError, TelegramForbiddenError))


def is_chat_not_found(err: TelegramAPIError) -> bool:
    return _is_bad_request(err, "chat not found")


def is_message_error(err: TelegramAPIError) -> bool:
    """Something is wrong with the message itself: it is gone, too long, cannot be forwarded and so on"""
    return _is_bad_request(err, *_MESSAGE_ERRORS)


def _is_bad_request(err: TelegramAPIError, *phrases: str) -> bool:
    description = err.message.lower()
    return isinstance(err, TelegramBadRequest) and any(phrase in description for phrase in phrases)
