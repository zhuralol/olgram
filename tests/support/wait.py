import asyncio
import time


async def eventually(check, timeout: float = 2.0):
    """Repeat the async `check` until it returns something truthy, and return that value.

    Handlers finish part of their work in fire-and-forget tasks, so the database and Redis change a bit later
    than the webhook answers.
    """
    deadline = time.monotonic() + timeout
    while True:
        value = await check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Condition was not met in {timeout} s, last value: {value!r}")
        await asyncio.sleep(0.01)
