import asyncio
from tortoise import Tortoise
from olgram.migrations.custom import migrate
from olgram.settings import DatabaseSettings


async def main():
    DatabaseSettings.cryptor()  # проверить ключ до запуска остальных контейнеров
    try:
        await migrate()
    finally:
        await Tortoise.close_connections()


if __name__ == '__main__':
    asyncio.run(main())
