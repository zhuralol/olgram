"""Shows how the real Telegram answers in the cases that topics depend on (server/errors.py, server/topics.py).

You need a TEST bot that no Zhugram uses, and a test supergroup with topics where the bot is an administrator who can
manage topics and delete messages. The script creates topics there and deletes them at the end.

    TEST_BOT_TOKEN=... TEST_GROUP_ID=-100... .venv/bin/python docs/superpowers/notes/check_topics.py

It prints neither the token nor the group. Every line should say "as expected".
"""
import asyncio
import os

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError


async def main():
    group = int(os.environ["TEST_GROUP_ID"])
    async with Bot(os.environ["TEST_BOT_TOKEN"]) as bot:
        info = await bot.get_webhook_info()
        if info.url:
            raise SystemExit("This bot has a webhook, so something uses it. Take another bot")

        async def check(title, call, *expected):
            """`expected`: parts of possible error texts; without them the call must succeed"""
            try:
                result, error = await call, None
            except TelegramAPIError as err:
                result, error = None, err.message
            good = any(text in error.lower() for text in expected) if error else not expected
            print(f"{'as expected' if good else 'DIFFERENT  '} | {title}: {error or 'success'}", flush=True)
            await asyncio.sleep(1)
            return result

        source = await bot.send_message(group, "Checking topics, please wait")
        topic = await check("create a topic", bot.create_forum_topic(group, "Check 1"))
        gone = await check("create another topic", bot.create_forum_topic(group, "Check 2"))
        if not topic or not gone:
            raise SystemExit("Cannot continue without topics")
        await check("copy into a topic", bot.copy_message(group, group, source.message_id,
                                                          message_thread_id=topic.message_thread_id))
        await check("reopen an open topic", bot.reopen_forum_topic(group, topic.message_thread_id),
                    "not_modified", "not modified")
        await check("close a topic", bot.close_forum_topic(group, topic.message_thread_id))
        await check("copy into a closed topic", bot.copy_message(group, group, source.message_id,
                                                                 message_thread_id=topic.message_thread_id))
        await check("reopen a closed topic", bot.reopen_forum_topic(group, topic.message_thread_id))
        await check("delete a topic", bot.delete_forum_topic(group, gone.message_thread_id))
        missing = ("message thread not found", "topic_deleted", "topic_id_invalid")
        await check("copy into a deleted topic", bot.copy_message(
            group, group, source.message_id, message_thread_id=gone.message_thread_id), *missing)
        await check("send text into a deleted topic", bot.send_message(
            group, "This must not appear in General", message_thread_id=gone.message_thread_id), *missing)
        copies = await check("copy two messages, one does not exist", bot.copy_messages(
            group, group, [source.message_id, source.message_id + 100000]))
        print(f"{'as expected' if copies and len(copies) == 1 else 'DIFFERENT  '} | copies made: {len(copies or [])}")
        await check("delete the check topic", bot.delete_forum_topic(group, topic.message_thread_id))
        await bot.delete_messages(group, [source.message_id, *(copy.message_id for copy in copies or [])])


asyncio.run(main())
