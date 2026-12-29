import asyncio
import argparse
import logging
import signal
from contextlib import AsyncExitStack, suppress

from aiogram.types import BotCommand, ErrorEvent
from tortoise import Tortoise

from zhugram.models.models import Bot
from zhugram.router import bot, dp
from zhugram.settings import TORTOISE_ORM, DatabaseSettings, ZhugramSettings
from zhugram.utils.permissions import AccessMiddleware
from server.custom import close_redis, init_redis
from server.errors import describe, hide_exception_texts

import zhugram.commands.menu  # noqa: F401
import zhugram.commands.bots  # noqa: F401
import zhugram.commands.start  # noqa: F401
import zhugram.commands.bot_actions  # noqa: F401
import zhugram.commands.info  # noqa: F401
import zhugram.commands.promo  # noqa: F401
import zhugram.commands.admin  # noqa: F401
from locales.locale import _

from server.server import start_server, update_webhooks

_FINISH_TIMEOUT = 10  # секунд на завершение хендлеров Zhugram при остановке, потом они отменяются


async def init_database():
    await Tortoise.init(config=TORTOISE_ORM)


async def log_error(event: ErrorEvent):
    """Без этого хендлера aiogram пишет в лог текст исключения целиком, а в нём может быть сообщение пользователя"""
    logging.error("Update %s of Zhugram failed: %s", event.update.update_id, describe(event.exception))


async def init_zhugram():
    access = AccessMiddleware(ZhugramSettings.admin_ids())
    dp.message.middleware(access)
    dp.callback_query.middleware(access)
    dp.errors.register(log_error)
    await bot.set_my_commands(
        [
            BotCommand(command="start", description=_("Запустить бота")),
            BotCommand(command="addbot", description=_("Добавить бот")),
            BotCommand(command="mybots", description=_("Управление ботами")),
            BotCommand(command="help", description=_("Справка"))
        ]
    )


async def stop_polling(polling: asyncio.Task):
    if not polling.done():
        await dp.stop_polling()
    await polling  # если polling завершился с ошибкой, она появится здесь


async def cancel_and_wait(task: asyncio.Task):
    task.cancel()
    await asyncio.wait([task])


def cancel_on_signals(task: asyncio.Task):
    """Первый SIGTERM или SIGINT останавливает программу аккуратно, второй - сразу"""
    loop = asyncio.get_running_loop()
    signals = (signal.SIGTERM, signal.SIGINT)

    def cancel():
        for number in signals:
            loop.remove_signal_handler(number)
        task.cancel()

    for number in signals:
        loop.add_signal_handler(number, cancel)


async def run(with_zhugram: bool, with_server: bool):
    """Работать до сигнала или до ошибки polling"""
    hide_exception_texts()
    DatabaseSettings.cryptor()  # с негодным ключом лучше не запускаться, чем не суметь добавить бота
    cancel_on_signals(asyncio.current_task())

    # При выходе всё закрывается в обратном порядке: сначала то, что пользуется остальным
    async with AsyncExitStack() as resources:
        resources.push_async_callback(Tortoise.close_connections)
        await init_database()
        resources.push_async_callback(bot.session.close)
        resources.push_async_callback(close_redis)
        await init_redis()
        await init_zhugram()

        if with_server:
            print("Run zhugram server")
            runner = await start_server()
            resources.push_async_callback(runner.cleanup)
        if with_zhugram:
            print("Run zhugram polling")
            await bot.delete_webhook()  # иначе getUpdates не работает
            # Боты, добавленные старой версией, зарегистрированы без секрета. Zhugram работает, не дожидаясь их
            resources.push_async_callback(cancel_and_wait, asyncio.create_task(update_webhooks(await Bot.all())))
            # allowed_updates=None: не менять настройку, которую помнит Telegram
            polling = asyncio.create_task(dp.start_polling(bot, allowed_updates=None, handle_signals=False,
                                                           close_bot_session=False,
                                                           tasks_shutdown_timeout=_FINISH_TIMEOUT))
            resources.push_async_callback(stop_polling, polling)
            await asyncio.wait([polling])
        else:
            await asyncio.Event().wait()


def main():
    parser = argparse.ArgumentParser("Zhugram bot and feedback server")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--noserver", help="Не запускать сервер обратной связи, только сам Zhugram", action="store_true")
    group.add_argument("--onlyserver", help="Запустить только сервер обратной связи, без Zhugram", action="store_true")
    args = parser.parse_args()

    with suppress(asyncio.CancelledError):  # остановка по сигналу
        asyncio.run(run(with_zhugram=not args.onlyserver, with_server=not args.noserver))


if __name__ == '__main__':
    main()
