"""Registration of webhooks and start of the relay server."""
import aiohttp
from aiohttp.test_utils import unused_port

from olgram.settings import ServerSettings
from server.server import register_token, start_server, unregister_token


async def test_register_token(tg, make_bot):
    bot = await make_bot()

    assert await register_token(bot) is True

    assert [call.method for call in tg.calls] == ["deletewebhook", "setwebhook", "setmycommands"]
    [webhook] = tg.of("setWebhook")
    assert webhook.token == "1000:AAA"
    assert webhook.params == {"url": f"https://example.org:443/{bot.code}", "max_connections": "1",
                              "drop_pending_updates": "true"}


async def test_register_token_with_an_own_certificate(tg, make_bot, monkeypatch, tmp_path):
    (tmp_path / "public.pem").write_bytes(b"certificate")
    monkeypatch.setenv("CUSTOM_CERT", "true")
    monkeypatch.setattr(ServerSettings, "public_path", lambda: str(tmp_path / "public.pem"))
    bot = await make_bot()

    await register_token(bot)

    [webhook] = tg.of("setWebhook")
    assert webhook.uploads["certificate"] == b"certificate"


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
