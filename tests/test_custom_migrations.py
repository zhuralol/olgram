"""Migrations of zhugram/migrations/custom.py, which aerich cannot express."""
from datetime import timedelta

import pytest
from tortoise import Tortoise

from zhugram.migrations.custom import migrate, upgrade_2
from zhugram.models.models import MetaInfo


@pytest.fixture
async def meta_info(database):
    """The only row of MetaInfo. The table is not cleared between tests, so the row is put back afterwards"""
    row = await MetaInfo.first()
    version = row.version
    yield row
    await MetaInfo.all().delete()
    await MetaInfo.create(version=version)


async def test_upgrade_2_prolongs_every_key_but_threads(meta_info, redis_client):
    meta_info.version = 1
    await meta_info.save()
    redis_client.set("thread_1_2", "10")
    redis_client.set("1_5", "7")

    await upgrade_2()

    lifetime = timedelta(milliseconds=redis_client.pttl("1_5"))
    assert timedelta(days=180) - timedelta(minutes=1) < lifetime <= timedelta(days=180)
    assert redis_client.pttl("thread_1_2") == -1  # still without a lifetime
    assert (await MetaInfo.first()).version == 2


async def test_migrate_fails_without_meta_info(meta_info):
    await MetaInfo.all().delete()
    await Tortoise.close_connections()  # migrate() connects by itself

    with pytest.raises(AttributeError):
        await migrate()

    assert await MetaInfo.all().count() == 0
