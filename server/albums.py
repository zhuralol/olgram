"""Telegram sends an album as separate messages, maybe to different servers. Here they are gathered in Redis.

The hash of an album has a field for each part ("1" if its caption makes the album internal) and the field "decision":
    internal - not sent to the person
    sending, sent, failed - what happened to the album
There is no decision while the parts are being gathered. Scripts run in Redis one at a time, so exactly one part
decides, and a part is either in its list or late.
"""
import asyncio
import typing as ty
from dataclasses import dataclass

from aiogram import types

from zhugram.settings import ServerSettings
from server.storage import redis

WAIT_SECONDS = 1.5

_FUNCTIONS = """
local function decision() return redis.call('HGET', KEYS[1], 'decision') end
local function parts()
    local ids, internal = {}, false
    local fields = redis.call('HGETALL', KEYS[1])
    for i = 1, #fields, 2 do
        if fields[i] ~= 'decision' then
            table.insert(ids, fields[i])
            if fields[i + 1] == '1' then internal = true end
        end
    end
    return ids, internal
end
local function decide(value)
    redis.call('HSET', KEYS[1], 'decision', value)
end
"""
_ADD = _FUNCTIONS + """
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
redis.call('PEXPIRE', KEYS[1], ARGV[3])
return decision() or ''
"""
_DECIDE = _FUNCTIONS + """
if decision() then return {} end
local ids, internal = parts()
decide(internal and 'internal' or 'sending')
return internal and {} or ids
"""
_EDIT = _FUNCTIONS + """
if redis.call('HEXISTS', KEYS[1], ARGV[1]) == 0 then return 'unknown' end
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
return decision() or 'gathering'
"""
_RESEND = _FUNCTIONS + """
if decision() ~= 'internal' and decision() ~= 'failed' then return {} end
local ids, internal = parts()
decide(internal and 'internal' or 'sending')
return internal and {} or ids
"""


@dataclass
class Album:
    bot_id: int
    chat_id: int
    group_id: str

    @classmethod
    def of(cls, bot_id: int, message: types.Message) -> "Album":
        return cls(bot_id, message.chat.id, message.media_group_id)

    @property
    def _key(self) -> str:
        return f"album_{self.bot_id}_{self.chat_id}_{self.group_id}"

    @property
    def _copies_key(self) -> str:
        return f"album_copies_{self.bot_id}_{self.chat_id}_{self.group_id}"

    async def add(self, message_id: int, internal: bool) -> str:
        """Returns the decision if this part is late, or an empty string"""
        return await redis().eval(_ADD, 1, self._key, message_id, int(internal), ServerSettings.redis_timeout_ms())

    async def gather(self) -> ty.List[int]:
        """Wait for other parts. Returns all of them to the one caller that must send the album"""
        await asyncio.sleep(WAIT_SECONDS)
        return _sorted_ids(await redis().eval(_DECIDE, 1, self._key))

    async def edit(self, message_id: int, internal: bool) -> str:
        """Returns the decision, 'gathering' if there is none yet, or 'unknown' if there is no such part"""
        return await redis().eval(_EDIT, 1, self._key, message_id, int(internal))

    async def take_unsent(self) -> ty.List[int]:
        """The parts to send now, if the album was not sent and is not internal any more"""
        return _sorted_ids(await redis().eval(_RESEND, 1, self._key))

    async def decide(self, decision: str) -> None:
        await redis().hset(self._key, "decision", decision)

    async def remember_copies(self, person_id: int, copy_ids: ty.List[int]) -> None:
        await redis().rpush(self._copies_key, *(f"{person_id};{copy_id}" for copy_id in copy_ids))
        await redis().pexpire(self._copies_key, ServerSettings.redis_timeout_ms())

    async def copies(self) -> ty.Tuple[ty.Optional[int], ty.List[int]]:
        """The person and the messages they got"""
        pairs = [value.split(";") for value in await redis().lrange(self._copies_key, 0, -1)]
        return (int(pairs[0][0]) if pairs else None), [int(copy_id) for _, copy_id in pairs]

    async def forget_copies(self) -> None:
        await redis().delete(self._copies_key)


def _sorted_ids(values: ty.List[str]) -> ty.List[int]:
    return sorted(map(int, values))
