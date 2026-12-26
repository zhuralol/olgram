"""The fake Bot API hides the differences between clients: how they name a reply and how they attach a file."""
import json

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

REPLY = {"message_id": 5, "chat_id": 7}


def json_answer():
    return web.json_response({"method": "sendMessage", "chat_id": 7, "text": "hi", "reply_parameters": REPLY})


def multipart_answer():
    writer = aiohttp.MultipartWriter("form-data")
    fields = {"method": "sendMessage", "chat_id": "7", "text": "hi", "reply_parameters": json.dumps(REPLY)}
    for name, value in fields.items():
        writer.append(value).set_content_disposition("form-data", name=name)
    return web.Response(body=writer)


async def test_reply_parameters_in_a_request(tg):
    async with aiohttp.ClientSession() as session:
        data = {"chat_id": "7", "text": "hi", "reply_parameters": json.dumps(REPLY)}
        async with session.post(f"{tg.base_url}/bot1000:AAA/sendMessage", data=data) as response:
            assert response.status == 200

    [call] = tg.of("sendMessage")
    assert call.params["reply_to_message_id"] == "5"


@pytest.mark.parametrize("answer", [json_answer, multipart_answer])
async def test_reply_parameters_in_a_webhook_answer(tg, answer):
    async def webhook(_):
        return answer()

    app = web.Application()
    app.router.add_post("/", webhook)
    async with TestClient(TestServer(app)) as client:
        async with client.post("/") as response:
            await tg.record_webhook_answer("1000:AAA", response)

    [call] = tg.of("sendMessage")
    assert call.params["chat_id"] == "7"
    assert call.params["reply_to_message_id"] == "5"


@pytest.mark.parametrize("fields", [
    {"photo": b"data"},
    {"photo": "attach://some_name", "some_name": b"data"},
], ids=["direct", "attached"])
async def test_uploaded_file(tg, fields):
    form = aiohttp.FormData({"chat_id": "7"})
    for name, value in fields.items():
        form.add_field(name, value, filename="photo.jpg" if isinstance(value, bytes) else None)
    async with aiohttp.ClientSession() as session:
        async with session.post(f"{tg.base_url}/bot1000:AAA/sendPhoto", data=form) as response:
            assert response.status == 200

    [call] = tg.of("sendPhoto")
    assert call.uploads == {"photo": b"data"}
