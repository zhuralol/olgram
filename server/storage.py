"""What the relay remembers in Redis: the connection, the keys, and who wrote which message."""
import typing as ty
from datetime import datetime, timedelta, timezone

from aiogram import types
from redis.asyncio import BlockingConnectionPool, Redis

from zhugram.models.models import Bot
from zhugram.settings import ServerSettings

# A relay waits for Redis rather than fails: a message whose author was not saved cannot be answered
_REDIS_CONNECTIONS = 50
_REDIS_TIMEOUT = 60  # seconds to wait for a free connection, for a new one and for an answer

# How far the date of a message and the time of its key may be apart: Telegram and Redis may be slow
_KEY_DELAY = timedelta(minutes=10)

_redis: ty.Optional[Redis] = None


async def init_redis():
    global _redis
    _redis = Redis.from_pool(BlockingConnectionPool.from_url(  # close_redis() closes the pool too
        ServerSettings.redis_path(), decode_responses=True, max_connections=_REDIS_CONNECTIONS,
        timeout=_REDIS_TIMEOUT, socket_timeout=_REDIS_TIMEOUT, socket_connect_timeout=_REDIS_TIMEOUT))
    await _redis.ping()  # from_pool does not connect: fail at startup if Redis is unreachable


async def close_redis():
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


def redis() -> Redis:
    return _redis


def tag_key(bot_id: int, user_id: int) -> str:
    return f"tag_{bot_id}_{user_id}"


def copy_key(bot_id: int, orig_message: types.Message) -> str:
    """Under this key: which message of which person is the copy of the operator's message"""
    return f"em_{bot_id}_{orig_message.chat.id}_{orig_message.message_id}"


def _author_key(bot_id: int, chat_id: int, message_id: int) -> str:
    return f"{bot_id}_{chat_id}_{message_id}"  # every chat numbers its messages from 1


def _old_author_key(bot_id: int, message_id: int) -> str:
    return f"{bot_id}_{message_id}"


async def remember_author(bot: Bot, super_chat_id: int, sent: ty.Union[types.Message, types.MessageId],
                          message: types.Message):
    """Save who wrote the message that the bot has sent to the operators"""
    await _redis.set(_author_key(bot.pk, super_chat_id, sent.message_id), message.chat.id,
                     px=ServerSettings.redis_timeout_ms())


async def find_author(bot: Bot, sent: types.Message) -> ty.Optional[str]:
    """Who wrote the message that the bot has sent to the operators"""
    author = await _redis.get(_author_key(bot.pk, sent.chat.id, sent.message_id))
    if author:
        return author

    # TODO: remove 180 days after the release of stage 1, when all these keys are gone.
    # Such a key has no chat, and the number may belong to a message in a chat that the bot used before. Then the key
    # was not written at the time of this message
    old_key = _old_author_key(bot.pk, sent.message_id)
    author, time_left = await _redis.get(old_key), await _redis.pttl(old_key)
    if not author or time_left < 0:
        return None
    written_at = datetime.now(timezone.utc) - timedelta(milliseconds=ServerSettings.redis_timeout_ms() - time_left)
    return author if abs(written_at - sent.date) < _KEY_DELAY else None
