"""Registration of webhooks and start of the relay server."""
import aiohttp
import pytest
from aiohttp.test_utils import unused_port

from zhugram.settings import ServerSettings
from server import server
from server.server import register_token, start_server, unregister_token, update_webhooks


async def test_register_token(tg, make_bot):
    bot = await make_bot()

    assert await register_token(bot) is True

    assert [call.method for call in tg.calls] == ["deletewebhook", "setwebhook", "setmycommands"]
    [webhook] = tg.of("setWebhook")
    assert webhook.token == "1000:AAA"
    assert webhook.params == {"url": f"https://example.org:443/{bot.code}", "max_connections": "1",
                              "drop_pending_updates": "true", "secret_token": bot.webhook_secret()}


async def test_register_token_with_an_own_certificate(tg, make_bot, monkeypatch, tmp_path):
    (tmp_path / "public.pem").write_bytes(b"certificate")
    monkeypatch.setenv("CUSTOM_CERT", "true")
    monkeypatch.setattr(ServerSettings, "public_path", lambda: str(tmp_path / "public.pem"))
    bot = await make_bot()

    await register_token(bot)

    [webhook] = tg.of("setWebhook")
    assert webhook.uploads["certificate"] == b"certificate"


def webhook_info(url):
    return {"url": url, "has_custom_certificate": False, "pending_update_count": 3}


@pytest.mark.parametrize("host", ["example.org:443", "old.example.org"])
async def test_update_webhooks(tg, make_bot, capsys, host):
    """The secret goes only to our own address, whatever address Telegram has now, and waiting messages are kept"""
    bot = await make_bot()
    tg.respond("getWebhookInfo", webhook_info(f"https://{host}/{bot.code}"))

    await update_webhooks([bot])

    assert [call.method for call in tg.calls] == ["getwebhookinfo", "setwebhook"]
    [webhook] = tg.of("setWebhook")
    assert webhook.token == "1000:AAA"
    assert webhook.params == {"url": f"https://example.org:443/{bot.code}", "max_connections": "1",
                              "drop_pending_updates": "false", "secret_token": bot.webhook_secret()}
    assert "Webhooks: 1 updated, 0 not used, 0 failed" in capsys.readouterr().out


@pytest.mark.parametrize("url", ["", "https://example.com/another-service"])
async def test_update_webhooks_leaves_a_bot_used_elsewhere(tg, make_bot, capsys, url):
    bot = await make_bot()
    tg.respond("getWebhookInfo", webhook_info(url))

    await update_webhooks([bot])

    assert tg.of("setWebhook") == []
    assert "Webhooks: 0 updated, 1 not used, 0 failed" in capsys.readouterr().out


async def test_update_webhooks_goes_on_after_unusable_bots(tg, make_bot, capsys):
    malformed, revoked, bot = [await make_bot(token=token) for token in ("no colon", "2000:BBB", "3000:CCC")]
    undecryptable = await make_bot(token="4000:DDD")
    undecryptable.token = "not encrypted"
    tg.respond("getWebhookInfo", webhook_info(f"https://example.org:443/{bot.code}"))
    tg.fail("getWebhookInfo", "Unauthorized", code=401)

    await update_webhooks([revoked])
    await update_webhooks([malformed, undecryptable, bot])

    assert [call.token for call in tg.of("setWebhook")] == ["3000:CCC"]
    out = capsys.readouterr().out
    assert "Webhooks: 0 updated, 1 not used, 0 failed" in out
    assert "Webhooks: 1 updated, 2 not used, 0 failed" in out


@pytest.mark.parametrize("failure", [("Bad Gateway", 502, None), ("Too Many Requests", 429, {"retry_after": 1})])
async def test_update_webhooks_tries_again(tg, make_bot, monkeypatch, capsys, caplog, failure):
    monkeypatch.setattr(server, "_RETRY_DELAY", 0)
    bot = await make_bot()
    tg.respond("getWebhookInfo", webhook_info(f"https://example.org:443/{bot.code}"))

    tg.fail("setWebhook", *failure, times=2)
    await update_webhooks([bot])
    assert "Webhooks: 1 updated, 0 not used, 0 failed" in capsys.readouterr().out

    tg.fail("setWebhook", *failure, times=3)
    await update_webhooks([bot])
    assert "Webhooks: 0 updated, 0 not used, 1 failed" in capsys.readouterr().out
    assert f"webhook of bot {bot.id}" in caplog.text
    assert "1000:AAA" not in caplog.text
    assert bot.webhook_secret() not in caplog.text


async def test_unregister_token(tg):
    await unregister_token("1000:AAA")

    [call] = tg.calls
    assert (call.token, call.method, call.params) == ("1000:AAA", "deletewebhook", {"drop_pending_updates": "true"})


async def test_start_server(monkeypatch):
    port = unused_port()
    monkeypatch.setattr(ServerSettings, "app_port", lambda: port)

    runner = await start_server()

    try:
        async with aiohttp.ClientSession() as session, session.post(f"http://localhost:{port}/x") as response:
            assert response.status == 404
    finally:
        await runner.cleanup()
