import asyncio

from sqlalchemy import text

from app.deployment import DATA_CONTRACT, compatible
from tests.fixtures.finance import create_batch, income, record


async def test_rollback_compatibility_reads_real_data_without_changing_it(core, database_url):
    database, financial, _ = core
    await record(financial, income(100000))
    pending = await financial.prepare(create_batch(income(123)))
    assert await asyncio.to_thread(compatible, DATA_CONTRACT, database_url)
    assert not await asyncio.to_thread(compatible, "finance-v2", database_url)
    async with database.transaction() as repo:
        assert (await repo.operation(pending.id)) == pending
        assert len(await repo.transactions()) == 1


async def test_schema_change_blocks_automatic_rollback(core, database_url):
    async with core[0].engine.begin() as connection:
        await connection.execute(text("UPDATE alembic_version SET version_num = 'future'"))
    assert not await asyncio.to_thread(compatible, DATA_CONTRACT, database_url)


async def test_stored_data_contract_blocks_rollback_with_same_schema(core, database_url):
    async with core[0].transaction() as repo:
        await repo.set_setting("deployment_data_contract", "finance-v999")
    assert not await asyncio.to_thread(compatible, DATA_CONTRACT, database_url)


async def test_unreadable_future_payload_blocks_rollback(core, database_url):
    import pytest
    from pydantic import ValidationError

    pending = await core[1].prepare(create_batch(income(123)))
    async with core[0].engine.begin() as connection:
        await connection.execute(
            text("UPDATE pending_operations SET payload_json = :payload WHERE id = :id"),
            {"payload": '{"operation_type":"future_type"}', "id": pending.id},
        )
    with pytest.raises(ValidationError):
        await asyncio.to_thread(compatible, DATA_CONTRACT, database_url)
