"""What aiogram itself writes to the log must not quote messages."""
import logging

import pytest
from aiogram.exceptions import ClientDecodeError, TelegramBadRequest
from aiogram.methods import GetUpdates
from aiogram.types import Update
from pydantic import ValidationError

from server.errors import hide_exception_texts

SECRET = "my secret"


@pytest.fixture(autouse=True, params=["aiogram.dispatcher", "aiogram.event"])
def logger(request):
    names = ("aiogram.dispatcher", "aiogram.event")
    filters = {name: list(logging.getLogger(name).filters) for name in names}
    hide_exception_texts()
    yield logging.getLogger(request.param)
    for name in names:
        logging.getLogger(name).filters[:] = filters[name]


def decode_error() -> ClientDecodeError:
    data = {"update_id": SECRET}
    try:
        Update.model_validate(data)
    except ValidationError as err:
        return ClientDecodeError("Failed to deserialize object", err, data)


def test_decode_error_says_only_where_it_happened(logger, caplog):
    logger.error("Failed to fetch updates - %s: %s", "ClientDecodeError", decode_error())

    assert "ClientDecodeError" in caplog.text and "update_id" in caplog.text and "int_parsing" in caplog.text
    assert SECRET not in caplog.text


def test_traceback_is_kept_without_the_exception_text(logger, caplog):
    try:
        raise ValueError(SECRET)
    except ValueError as err:
        logger.exception("Update id=%d: %s", 5, err)

    assert "Update id=5: ValueError" in caplog.text
    assert "test_traceback_is_kept_without_the_exception_text" in caplog.text
    assert SECRET not in caplog.text


def test_text_of_telegram_is_kept(logger, caplog):
    logger.error("Failed: %s", TelegramBadRequest(GetUpdates(), "Bad Request: chat not found"))

    assert "chat not found" in caplog.text
