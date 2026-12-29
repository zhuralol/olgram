from aiocache import cached
import hashlib
import logging
from aiogram import Bot as AioBot
from aiogram.enums import ChatMemberStatus
from aiogram.types import ChatMemberRestricted, InlineQuery, InputTextMessageContent, InlineQueryResultArticle

from zhugram.models.models import Bot
from server.errors import describe
import typing as ty

_logger = logging.getLogger(__name__)

_MEMBER_STATUSES = (ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.MEMBER)


@cached(ttl=60)
async def get_phrases(bot: Bot) -> ty.List:
    objects = await bot.answers
    return [obj.text for obj in objects]


async def check_chat_member(chat_id: int, user_id: int, bot: AioBot) -> bool:
    member = await bot.get_chat_member(chat_id, user_id)
    if isinstance(member, ChatMemberRestricted):
        return member.is_member  # restrictions stay after a person leaves
    return member.status in _MEMBER_STATUSES


@cached(ttl=60)
async def check_permissions(inline_query: InlineQuery, bot: Bot):
    user_id = inline_query.from_user.id
    super_chat_id = await bot.super_chat_id()

    if super_chat_id == user_id:
        return True

    if super_chat_id < 0:  # Group chat
        is_member = await check_chat_member(super_chat_id, user_id, inline_query.bot)
        return is_member

    return False


async def inline_handler(inline_query: InlineQuery, bot: Bot):
    try:
        await _answer_with_phrases(inline_query, bot)
    except Exception as err:  # not worth a repetition by Telegram: the person has typed something else by then
        _logger.error("Inline query of bot %s failed: %s", bot.id, describe(err))


async def _answer(inline_query: InlineQuery, items: ty.List[InlineQueryResultArticle]):
    # By default Telegram may show the answer to other people who type the same
    await inline_query.answer(results=items, is_personal=True, cache_time=0)


async def _answer_with_phrases(inline_query: InlineQuery, bot: Bot):
    # Check permissions at first
    allow = await check_permissions(inline_query, bot)
    if not allow:
        return await _answer(inline_query, [])  # forbidden

    all_phrases = await get_phrases(bot)
    phrases = [phrase for phrase in all_phrases if inline_query.query.lower() in phrase.lower()]
    items = []
    for phrase in phrases:

        input_content = InputTextMessageContent(message_text=phrase)
        result_id: str = hashlib.md5(phrase.encode()).hexdigest()
        item = InlineQueryResultArticle(
            id=result_id,
            title=phrase,
            input_message_content=input_content,
        )
        items.append(item)

    await _answer(inline_query, items)
