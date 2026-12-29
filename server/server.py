import asyncio
import typing as ty
from urllib.parse import urlsplit

from aiogram import Bot as AioBot
from aiogram.exceptions import TelegramAPIError, TelegramNetworkError, TelegramRetryAfter, TelegramServerError
from aiogram.types import BotCommand, FSInputFile
from aiogram.utils.token import TokenValidationError
from zhugram.models.models import Bot
from aiohttp import web
import ssl
from zhugram.settings import ServerSettings
from locales.locale import _
from .errors import describe, is_unreachable
from .webhook import create_app

import logging


logger = logging.getLogger(__name__)

_PARALLEL_UPDATES = 20  # ботов одновременно
_ATTEMPTS = 3
_RETRY_DELAY = 2  # секунд


def path_for_bot(bot: Bot) -> str:
    return "/" + str(bot.code)


def url_for_bot(bot: Bot) -> str:
    return f"https://{ServerSettings.hook_host()}:{ServerSettings.hook_port()}" + path_for_bot(bot)


async def register_token(bot: Bot) -> bool:
    """
    Зарегистрировать токен
    :param bot: Бот
    :return: получилось ли
    """
    await unregister_token(bot.decrypted_token())

    async with AioBot(bot.decrypted_token()) as a_bot:
        res = await _set_webhook(a_bot, bot, drop_pending_updates=True)
        await a_bot.set_my_commands([
            BotCommand(command="/start", description=_("(Пере)запустить бота")),
            BotCommand(command="/security_policy", description=_("Политика конфиденциальности"))
        ])
        return res


async def _set_webhook(a_bot: AioBot, bot: Bot, drop_pending_updates: bool) -> bool:
    certificate = None
    if ServerSettings.use_custom_cert():
        certificate = FSInputFile(ServerSettings.public_path())
    return await a_bot.set_webhook(url_for_bot(bot), certificate=certificate, max_connections=1,
                                   drop_pending_updates=drop_pending_updates, secret_token=bot.webhook_secret())


async def update_webhooks(bots: ty.List[Bot]) -> None:
    """
    Передать Telegram секреты вебхуков: без секрета сервер не принимает обновления. Повторять безопасно, сообщения,
    которые ждут доставки, сохраняются
    :param bots: Боты
    """
    slots = asyncio.Semaphore(_PARALLEL_UPDATES)

    async def update(bot: Bot) -> ty.Optional[bool]:
        async with slots:
            return await _update_webhook(bot)

    results = await asyncio.gather(*map(update, bots))
    print(f"Webhooks: {results.count(True)} updated, {results.count(None)} not used, {results.count(False)} failed",
          flush=True)


async def _update_webhook(bot: Bot) -> ty.Optional[bool]:
    """True - обновлён, None - бот больше не работает с Zhugram, False - не получилось"""
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            async with AioBot(bot.decrypted_token()) as a_bot:
                info = await a_bot.get_webhook_info()
                # Адрес из ответа использовать нельзя: владелец бота может его изменить и так получить секрет
                if urlsplit(info.url).path != path_for_bot(bot):
                    return None
                await _set_webhook(a_bot, bot, drop_pending_updates=False)
                return True
        except (TokenValidationError, ValueError):  # ValueError: токен не расшифровать
            return None
        except TelegramAPIError as err:
            if is_unreachable(err):  # токен отозван
                return None
            is_temporary = isinstance(err, (TelegramNetworkError, TelegramServerError, TelegramRetryAfter))
            if not is_temporary or attempt == _ATTEMPTS:
                logger.error("Failed to update the webhook of bot %s, restart Zhugram to try again: %s",
                             bot.id, describe(err))
                return False
            await asyncio.sleep(err.retry_after if isinstance(err, TelegramRetryAfter) else _RETRY_DELAY)
        except Exception as err:
            logger.error("Failed to update the webhook of bot %s: %s", bot.id, describe(err))
            return False


async def unregister_token(token: str) -> None:
    """
    Удалить токен
    :param token: токен
    :return:
    """
    async with AioBot(token) as bot:
        await bot.delete_webhook(drop_pending_updates=True)


async def start_server() -> web.AppRunner:
    """
    Запустить сервер обратной связи
    :return: запущенный сервер, остановить его можно через cleanup()
    """
    context = None
    if ServerSettings.use_custom_cert():
        # TODO: sorry guys i actually broke this during NGINX migration
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(ServerSettings.public_path(), ServerSettings.priv_path())

    runner = web.AppRunner(create_app())
    await runner.setup()
    await web.TCPSite(runner, port=ServerSettings.app_port(), ssl_context=context).start()
    logger.info("Server initialization done")
    return runner
