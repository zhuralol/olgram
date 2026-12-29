import asyncio
import os
import subprocess
import sys
from pathlib import Path

# The settings are read on import, so the environment must be ready before any project import.
# Assigned unconditionally: the tests erase the database and Redis they are pointed at.
_REDIS_URL = "redis://localhost:6371/0"
os.environ.update({
    "BOT_TOKEN": "999:ZHUGRAM",
    "TOKEN_ENCRYPTION_KEY": "k" * 32,
    "O_LANG": "ru",
    "WEBHOOK_HOST": "example.org",
    "WEBHOOK_PORT": "443",
    "CUSTOM_CERT": "",
    "ADMIN_ID": "",
    "SUPERVISOR_ID": "",
    "POSTGRES_USER": "test_user",
    "POSTGRES_PASSWORD": "test_passwd",
    "POSTGRES_DB": "zhugram_test",
    "POSTGRES_HOST": "localhost:5401",
    "REDIS_PATH": _REDIS_URL,
})

import asyncpg  # noqa: E402
import pytest  # noqa: E402
import redis  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402
from tortoise import Tortoise  # noqa: E402

from zhugram.models.models import Bot, GroupChat, User  # noqa: E402
from zhugram.settings import TORTOISE_ORM  # noqa: E402
from server import custom  # noqa: E402
from tests.support import stack  # noqa: E402
from tests.support.fake_telegram import FakeTelegram  # noqa: E402

_PROJECT_DIR = Path(__file__).parent.parent
_KEPT_TABLES = ("aerich", "_custom_meta_info")  # filled by the migrations


async def _recreate_database():
    connection = await asyncpg.connect("postgres://test_user:test_passwd@localhost:5401/postgres")
    try:
        await connection.execute("DROP DATABASE IF EXISTS zhugram_test WITH (FORCE)")
        await connection.execute("CREATE DATABASE zhugram_test")
    finally:
        await connection.close()


@pytest.fixture(scope="session")
def migrated_database():
    """An empty database with the real migrations applied"""
    asyncio.run(_recreate_database())
    aerich = Path(sys.executable).parent / "aerich"
    result = subprocess.run([str(aerich), "upgrade"], cwd=str(_PROJECT_DIR), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, universal_newlines=True)
    assert result.returncode == 0, result.stdout


@pytest.fixture
async def database(migrated_database):
    await Tortoise.init(config=TORTOISE_ORM)
    connection = Tortoise.get_connection("default")
    rows = await connection.execute_query_dict("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    tables = ", ".join(f'"{row["tablename"]}"' for row in rows if row["tablename"] not in _KEPT_TABLES)
    # Ids are not restarted: server/inlines.py caches templates by bot id for a minute
    await connection.execute_script(f"TRUNCATE {tables} CASCADE")
    yield
    await Tortoise.close_connections()


@pytest.fixture
def redis_client():
    """A synchronous client that returns strings, whichever library the project uses"""
    client = redis.Redis.from_url(_REDIS_URL, decode_responses=True)
    client.flushdb()
    yield client
    client.close()


@pytest.fixture
async def tg():
    fake = FakeTelegram()
    await fake.start()
    stack.redirect_telegram(fake.base_url)
    yield fake
    await fake.stop()


async def _close_project_redis():
    if hasattr(custom, "close_redis"):
        await custom.close_redis()
    else:  # aioredis 1.3
        custom._redis.close()
        await custom._redis.wait_closed()


@pytest.fixture
async def relay(tg, database, redis_client):
    """Post an update to the webhook of a feedback bot and return the HTTP status"""
    await custom.init_redis()
    client = TestClient(TestServer(stack.relay_app()))
    await client.start_server()

    async def post(bot: Bot, update: dict) -> int:
        async with client.post(f"/{bot.code}", json=update, headers=stack.webhook_headers(bot)) as response:
            await tg.record_webhook_answer(bot.decrypted_token(), response)
            return response.status

    yield post
    await tg.settle()  # let fire-and-forget tasks finish before their connections are closed
    await client.close()
    await _close_project_redis()


@pytest.fixture
def make_bot(database):
    """Create a feedback bot; with `group_id` its messages go to that group instead of the owner"""
    async def make(owner_id=100, group_id=None, token="1000:AAA", **bot_fields) -> Bot:
        owner, _ = await User.get_or_create(telegram_id=owner_id)
        bot = await Bot.create(owner=owner, token=Bot.encrypted_token(token),
                               **{"name": "test_bot", **bot_fields})
        if group_id is not None:
            chat, _ = await GroupChat.get_or_create(chat_id=group_id, defaults={"name": "Ops"})
            await bot.group_chats.add(chat)
            bot.group_chat = chat
            await bot.save()
        return bot

    return make
