import asyncio
from tortoise import Tortoise
from olgram.migrations.custom import migrate


async def main():
    try:
        await migrate()
    finally:
        await Tortoise.close_connections()


if __name__ == '__main__':
    asyncio.run(main())
