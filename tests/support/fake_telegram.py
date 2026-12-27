"""A local HTTP server that plays the Telegram Bot API and records every call."""
from __future__ import annotations

import asyncio
import itertools
import json
import time
from collections import defaultdict
from dataclasses import dataclass, field

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

# Telegram always sends these in getMe, and newer clients require them
_GETME_FLAGS = (
    "can_join_groups", "can_read_all_group_messages", "supports_guest_queries", "supports_inline_queries",
    "needs_inline_query_location", "can_connect_to_business", "has_main_web_app", "has_topics_enabled",
    "allows_users_to_create_topics", "has_topic_sidebar", "can_manage_bots", "supports_join_request_queries",
)


@dataclass
class Call:
    token: str
    method: str  # lower-cased, e.g. "sendmessage"
    params: dict[str, str]
    result: object = None  # what the bot got in response; None if the call failed or came as a webhook answer
    uploads: dict[str, bytes] = field(default_factory=dict)  # contents of the uploaded files by parameter name


@dataclass
class _Failure:
    description: str
    code: int
    parameters: dict | None


class FakeTelegram:
    def __init__(self):
        self.base_url = ""
        self.calls: list[Call] = []
        self.files: dict[str, bytes] = {}  # files that bots can download, by file id
        self.drops_reused_connections = False  # close a connection on its second request, without an answer
        self._used_connections = set()
        self._failures: dict[str, list[_Failure]] = defaultdict(list)
        self._results: dict[str, object] = {}
        self._holds: dict[str, asyncio.Event] = {}
        self._message_ids = itertools.count(1001)
        self._last_call_at = 0.0
        app = web.Application()
        app.router.add_route("*", "/bot{token}/{method}", self._handle)
        app.router.add_get("/file/bot{token}/{file_id}", self._download)
        self._server = TestServer(app)

    async def start(self) -> None:
        await self._server.start_server()
        self.base_url = str(self._server.make_url("")).rstrip("/")

    async def stop(self) -> None:
        for release in self._holds.values():
            release.set()
        await self._server.close()

    def of(self, method: str) -> list[Call]:
        return [call for call in self.calls if call.method == method.lower()]

    def fail(self, method: str, description: str, code: int = 400, parameters: dict | None = None,
             times: int = 1) -> None:
        """Make the next `times` calls of `method` fail"""
        self._failures[method.lower()] += [_Failure(description, code, parameters)] * times

    def respond(self, method: str, result: object) -> None:
        """Return `result` from every call of `method` instead of the default"""
        self._results[method.lower()] = result

    def hold(self, method: str) -> asyncio.Event:
        """Record calls of `method` but do not respond until the returned event is set"""
        self._holds[method.lower()] = asyncio.Event()
        return self._holds[method.lower()]

    async def wait_for(self, method: str, count: int = 1, timeout: float = 2.0) -> list[Call]:
        """Wait until `method` was called at least `count` times"""
        deadline = time.monotonic() + timeout
        while len(self.of(method)) < count:
            if time.monotonic() > deadline:
                raise AssertionError(f"Expected {count} x {method} in {timeout} s, got calls: {self.calls}")
            await asyncio.sleep(0.01)
        return self.of(method)

    async def settle(self, quiet: float = 0.15) -> None:
        """Return once no call arrived for `quiet` seconds"""
        started_at = time.monotonic()
        while True:
            left = max(started_at, self._last_call_at) + quiet - time.monotonic()
            if left <= 0:
                return
            await asyncio.sleep(left)

    async def record_webhook_answer(self, token: str, response: aiohttp.ClientResponse) -> None:
        """A bot may call a method by putting it in the webhook response: record it like any other call"""
        if response.content_type == "application/json":
            body = await response.json()
            params = {key: _as_param(value) for key, value in (body or {}).items() if value is not None}
        elif response.content_type == "multipart/form-data":
            params = {}
            async for part in aiohttp.MultipartReader.from_response(response):
                params[part.name] = await part.text()
        else:
            return
        method = params.pop("method", None)
        if method:
            self._record(Call(token, method.lower(), params))

    def _record(self, call: Call) -> None:
        # Newer clients send reply_parameters instead of reply_to_message_id: tests see the same name for both
        if "reply_parameters" in call.params:
            reply = json.loads(call.params["reply_parameters"])
            call.params["reply_to_message_id"] = str(reply["message_id"])
        self.calls.append(call)
        self._last_call_at = time.monotonic()

    async def _handle(self, request: web.Request) -> web.Response:
        if self.drops_reused_connections:
            if request.protocol in self._used_connections:
                request.transport.close()
                return web.Response()
            self._used_connections.add(request.protocol)
        fields = {**request.query, **await request.post()}
        params = {key: value.filename if isinstance(value, web.FileField) else value
                  for key, value in fields.items()}
        call = Call(request.match_info["token"], request.match_info["method"].lower(), params,
                    uploads=_uploads(fields))
        self._record(call)
        if call.method in self._holds:
            await self._holds[call.method].wait()

        if self._failures[call.method]:
            failure = self._failures[call.method].pop(0)
            answer = {"ok": False, "error_code": failure.code, "description": failure.description}
            if failure.parameters:
                answer["parameters"] = failure.parameters
            return web.json_response(answer, status=failure.code)

        call.result = self._results[call.method] if call.method in self._results else self._default_result(call)
        return web.json_response({"ok": True, "result": call.result})

    async def _download(self, request: web.Request) -> web.Response:
        return web.Response(body=self.files[request.match_info["file_id"]])

    def _default_result(self, call: Call) -> object:
        bot = {"id": int(call.token.split(":")[0]), "is_bot": True, "first_name": "Bot", "username": "test_bot"}
        if call.method == "getme":
            return {**bot, **dict.fromkeys(_GETME_FLAGS, False)}
        if call.method == "getfile":
            file_id = call.params["file_id"]
            return {"file_id": file_id, "file_unique_id": file_id, "file_path": file_id}
        if call.method == "copymessage":
            return {"message_id": next(self._message_ids)}
        if call.method == "copymessages":
            return [{"message_id": next(self._message_ids)} for _ in json.loads(call.params["message_ids"])]
        if call.method == "createforumtopic":
            return {"message_thread_id": next(self._message_ids), "name": call.params["name"], "icon_color": 0}
        if call.method.startswith("send") or call.method == "forwardmessage":
            chat_id = int(call.params["chat_id"])
            chat = {"id": chat_id, "type": "private", "first_name": "Anna"} if chat_id > 0 else \
                {"id": chat_id, "type": "supergroup", "title": "Ops"}
            return {"message_id": next(self._message_ids), "date": int(time.time()), "chat": chat, "from": bot,
                    "text": call.params.get("text", "")}
        return True


def _uploads(fields: dict) -> dict[str, bytes]:
    contents = {key: value.file.read() for key, value in fields.items() if isinstance(value, web.FileField)}
    # A file may also come in a field with any name, which the parameter refers to
    for key, value in fields.items():
        if isinstance(value, str) and value.startswith("attach://"):
            contents[key] = contents.pop(value[len("attach://"):])
    return contents


def _as_param(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value)
