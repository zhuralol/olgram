from aiogram import Bot as AioBot
from aiogram.types import BotCommand, FSInputFile
from olgram.models.models import Bot
from aiohttp import web
import ssl
from olgram.settings import ServerSettings
from locales.locale import _
from .webhook import create_app

import logging


logger = logging.getLogger(__name__)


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
        certificate = None
        if ServerSettings.use_custom_cert():
            certificate = FSInputFile(ServerSettings.public_path())

        res = await a_bot.set_webhook(url_for_bot(bot), certificate=certificate, drop_pending_updates=True,
                                      max_connections=1)
        await a_bot.set_my_commands([
            BotCommand(command="/start", description=_("(Пере)запустить бота")),
            BotCommand(command="/security_policy", description=_("Политика конфиденциальности"))
        ])
        return res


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
