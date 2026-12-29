"""main.py as a process: what it starts in each mode, and how it stops."""
import asyncio
import os
import signal
import sys
import time
from contextlib import asynccontextmanager

import aiohttp
import pytest
from aiohttp.test_utils import unused_port

from tests.support.screen import popups, sent_texts
from tests.support.updates import callback, message, private_chat, user

_SCRIPT = """
import sys
from tests.support.stack import redirect_telegram
from zhugram.settings import ServerSettings
import main

base_url, port, *sys.argv[1:] = sys.argv[1:]
redirect_telegram(base_url)
ServerSettings.app_port = classmethod(lambda cls: int(port))
main.main()
"""


async def _answers(port: int) -> bool:
    try:
        async with aiohttp.ClientSession() as session, session.post(f"http://localhost:{port}/x") as response:
            return response.status == 404
    except aiohttp.ClientConnectionError:
        return False


async def _eventually_answers(port: int) -> None:
    deadline = time.monotonic() + 10
    while not await _answers(port):
        assert time.monotonic() < deadline, "The server did not start"
        await asyncio.sleep(0.05)


@asynccontextmanager
async def _running(tg, port: int, *mode: str, **environment: str):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", _SCRIPT, tg.base_url, str(port), *mode,
        env={**os.environ, "LOGLEVEL": "ERROR", **environment},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        yield process
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


@pytest.mark.parametrize("mode, has_polling, has_server, stop_signal", [
    ([], True, True, signal.SIGTERM),
    ([], True, True, signal.SIGINT),
    (["--noserver"], True, False, signal.SIGTERM),
    (["--onlyserver"], False, True, signal.SIGTERM),
])
async def test_starts_and_stops(tg, database, mode, has_polling, has_server, stop_signal):
    tg.hold("getUpdates")  # long polling: no updates yet
    port = unused_port()
    async with _running(tg, port, *mode) as process:
        await tg.wait_for("setMyCommands", timeout=20)
        if has_polling:
            await tg.wait_for("getUpdates", timeout=10)
        if has_server:
            await _eventually_answers(port)

        process.send_signal(stop_signal)
        output, errors = await asyncio.wait_for(process.communicate(), timeout=10)

    assert (process.returncode, errors.decode()) == (0, "")
    assert ("Run zhugram polling" in output.decode(), "Run zhugram server" in output.decode()) == \
        (has_polling, has_server)
    assert len(tg.of("deleteWebhook")) == len(tg.of("getUpdates")) == int(has_polling)
    assert not await _answers(port)
    assert all("allowed_updates" not in call.params for call in tg.of("getUpdates"))


async def test_undecodable_update_is_skipped(tg, database):
    """Telegram may add something that aiogram does not know yet. It must not stop Zhugram for everyone"""
    text = "my secret 123456789:" + "A" * 35
    known = message(user(3), private_chat(3), "/mybots")
    unknown = message(user(2), private_chat(2), text, forward_origin={"type": "new", "date": 1})
    release = tg.hold("getUpdates")
    async with _running(tg, unused_port(), "--noserver") as process:
        await tg.wait_for("getUpdates", timeout=20)
        tg.respond("getUpdates", [known, unknown])
        tg.hold("getUpdates")  # the next request waits: the fake would repeat the same updates forever
        release.set()
        await tg.wait_for("sendMessage", timeout=10)
        [_, following] = await tg.wait_for("getUpdates", count=2, timeout=10)

        process.send_signal(signal.SIGTERM)
        _, errors = await asyncio.wait_for(process.communicate(), timeout=10)

    assert process.returncode == 0
    assert following.params["offset"] == str(unknown["update_id"] + 1)
    assert [call.params["chat_id"] for call in tg.of("sendMessage")] == ["3"]
    log = errors.decode()
    assert f"Skipped update {unknown['update_id']}" in log
    assert "forward_origin" in log  # where the validation failed
    assert "secret" not in log and "AAAA" not in log
    assert "Traceback" not in log


async def test_admin_id_limits_access(tg, database):
    release = tg.hold("getUpdates")
    async with _running(tg, unused_port(), "--noserver", ADMIN_ID="1"):
        await tg.wait_for("getUpdates", timeout=20)
        tg.respond("getUpdates", [message(user(2), private_chat(2), "/mybots"), callback(user(2), "menu:0:0:0:0")])
        tg.hold("getUpdates")  # the next request waits: the fake would repeat the same updates forever
        release.set()
        await tg.wait_for("sendMessage")
        await tg.wait_for("answerCallbackQuery")

    assert sent_texts(tg) == ["Владелец бота ограничил доступ к этому функционалу 😞"]
    assert popups(tg) == ["Владелец бота ограничил доступ к этому функционалу😞"]


@pytest.mark.parametrize("mode, is_updated", [([], True), (["--noserver"], True), (["--onlyserver"], False)])
async def test_zhugram_updates_webhooks_at_start(tg, database, make_bot, mode, is_updated):
    bot = await make_bot()
    tg.respond("getWebhookInfo", {"url": f"https://example.org:443/{bot.code}", "has_custom_certificate": False,
                                  "pending_update_count": 0})
    tg.hold("getUpdates")
    port = unused_port()
    async with _running(tg, port, *mode) as process:
        if is_updated:
            await asyncio.wait_for(process.stdout.readuntil(b"Webhooks: 1 updated, 0 not used, 0 failed"), timeout=20)
        else:
            await _eventually_answers(port)
            await tg.settle()

        process.send_signal(signal.SIGTERM)
        _, errors = await asyncio.wait_for(process.communicate(), timeout=10)

    assert (process.returncode, errors.decode()) == (0, "")
    assert len(tg.of("setWebhook")) == int(is_updated)


async def test_stops_while_webhooks_are_updated(tg, database, make_bot):
    await make_bot()
    tg.hold("getWebhookInfo")
    tg.hold("getUpdates")
    async with _running(tg, unused_port(), "--noserver") as process:
        await tg.wait_for("getWebhookInfo", timeout=20)
        await tg.wait_for("getUpdates", timeout=10)  # Zhugram works meanwhile

        process.send_signal(signal.SIGTERM)
        _, errors = await asyncio.wait_for(process.communicate(), timeout=10)

    assert (process.returncode, errors.decode()) == (0, "")


async def test_does_not_start_with_a_short_key(tg, database):
    async with _running(tg, unused_port(), TOKEN_ENCRYPTION_KEY="short") as process:
        _, errors = await asyncio.wait_for(process.communicate(), timeout=20)

    assert process.returncode == 1
    assert "TOKEN_ENCRYPTION_KEY is too short" in errors.decode()
    assert tg.calls == []
