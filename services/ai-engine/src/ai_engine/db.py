"""PostgreSQL access with tenant scoping.

Every tenant-data operation runs inside `Database.tenant(org_id)`, which opens a transaction and
sets `app.current_org` (transaction-local). Row-level security then restricts every query to
that organization, so application code cannot read or write another tenant's rows by mistake.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool


class Database:
    def __init__(self, conninfo: str, max_size: int = 10) -> None:
        self.pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
            conninfo,
            min_size=1,
            max_size=max_size,
            open=False,
            kwargs={"row_factory": dict_row, "autocommit": False},
            connection_class=AsyncConnection[DictRow],
        )

    async def open(self) -> None:
        await self.pool.open(wait=False)  # don't block startup if the DB is still coming up

    async def close(self) -> None:
        await self.pool.close()

    @asynccontextmanager
    async def tenant(self, organization_id: UUID) -> AsyncIterator[AsyncConnection[DictRow]]:
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute("SELECT set_config('app.current_org', %s, true)", (str(organization_id),))
            yield conn
