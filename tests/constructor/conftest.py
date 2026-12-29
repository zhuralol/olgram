import pytest

from tests.support import stack


@pytest.fixture(autouse=True)
def constructor(tg, database):
    """The Zhugram bot talks to the fake Bot API and starts without unfinished dialogs"""
    stack.forget_dialogs()
