"""Read-only snapshot import from an external PostgreSQL database.

The connection string is validated (a real host and port, no Unix sockets or service files, not the platform's
own database), the host must resolve to an allowed address (the provider URL guard: metadata and link-local
addresses always blocked, private ones only when the server allows them), and every session is read-only
with short timeouts. Only the tables and columns the user picks are copied, up to a row limit; model-written
SQL never runs against the external database.
"""

import asyncio
import datetime
import decimal
import ipaddress
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from ai_engine.data.schema import TypedTable, identifier
from ai_engine.llm.url_guard import Resolver, UnsafeProviderUrl, _check_ip

MAX_IMPORT_ROWS = 50_000
MAX_DISCOVER_TABLES = 500
CONNECT_TIMEOUT = 5
STATEMENT_TIMEOUT_MS = 15_000
INT_TYPES = {"smallint", "integer", "bigint"}
REAL_TYPES = {"real", "double precision", "numeric", "decimal", "money"}


class ConnectionRefused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Target:
    host: str
    port: int
    dbname: str
    user: str

    def hint(self) -> str:
        return f"{self.user}@{self.host}:{self.port}/{self.dbname}"


def parse_target(dsn: str) -> Target:
    try:
        params = conninfo_to_dict(dsn)
    except psycopg.ProgrammingError as exc:
        raise ConnectionRefused("invalid_connection", "The connection string could not be parsed.") from exc
    forbidden = {
        "service",
        "servicefile",
        "passfile",
        "sslkey",
        "sslcert",
        "sslrootcert",
        "sslcrl",
        "hostaddr",
        "options",
        "krbsrvname",
        "gssencmode",
    }
    if forbidden & set(params):
        raise ConnectionRefused(
            "invalid_connection", "Only host, port, dbname, user, password and sslmode are allowed."
        )
    host = str(params.get("host") or "")
    if not host or host.startswith("/") or "," in host:
        raise ConnectionRefused("invalid_connection", "A single network host is required.")
    try:
        port = int(params.get("port") or 5432)
    except ValueError as exc:
        raise ConnectionRefused("invalid_connection", "The port is invalid.") from exc
    if not 1 <= port <= 65535 or not params.get("dbname") or not params.get("user"):
        raise ConnectionRefused("invalid_connection", "Host, port, database name and user are required.")
    return Target(host, port, str(params["dbname"]), str(params["user"]))


async def check_target(
    target: Target, platform_dsn: str, allow_private: bool, resolver: Resolver
) -> list[str]:
    """Resolve the host, refuse forbidden addresses and the platform's own database. Returns the addresses."""
    try:
        addresses = [str(ipaddress.ip_address(target.host))]
    except ValueError:
        try:
            addresses = await resolver(target.host, target.port)
        except OSError as exc:
            raise ConnectionRefused("unreachable", "The database host could not be resolved.") from exc
    if not addresses:
        raise ConnectionRefused("unreachable", "The database host could not be resolved.")
    for address in addresses:
        try:
            _check_ip(ipaddress.ip_address(address), allow_private)
        except UnsafeProviderUrl as exc:
            raise ConnectionRefused("forbidden_host", "This database host is not allowed.") from exc
    platform = parse_target(platform_dsn)
    if target.dbname == platform.dbname and target.port == platform.port:
        try:
            platform_addresses = {str(ipaddress.ip_address(platform.host))}
        except ValueError:
            platform_addresses = set(await resolver(platform.host, platform.port))
        if platform_addresses & set(addresses) or target.host == platform.host:
            raise ConnectionRefused(
                "forbidden_host", "The platform's own database cannot be used as a data source."
            )
    return addresses


async def _connect(dsn: str, address: str) -> psycopg.AsyncConnection[Any]:
    try:
        return await psycopg.AsyncConnection.connect(
            dsn,
            hostaddr=address,  # connect to the address we checked, not a second DNS answer
            connect_timeout=CONNECT_TIMEOUT,
            options=f"-c default_transaction_read_only=on -c statement_timeout={STATEMENT_TIMEOUT_MS}",
            autocommit=False,
            application_name="ragzentro-import",
        )
    except psycopg.Error as exc:
        raise ConnectionRefused("connection_failed", "Could not connect with these credentials.") from exc


async def discover(dsn: str, address: str) -> list[dict[str, Any]]:
    """Tables and columns the role can read (system schemas excluded)."""
    conn = await _connect(dsn, address)
    try:
        async with conn.transaction():
            await conn.execute("SET TRANSACTION READ ONLY")
            cur = await conn.execute(
                """SELECT c.table_schema, c.table_name, c.column_name, c.data_type
                   FROM information_schema.columns c
                   JOIN information_schema.tables t
                     ON t.table_schema = c.table_schema AND t.table_name = c.table_name
                   WHERE c.table_schema NOT IN ('pg_catalog', 'information_schema')
                     AND c.table_schema NOT LIKE 'pg_%%'
                     AND has_table_privilege(
                       quote_ident(c.table_schema) || '.' || quote_ident(c.table_name), 'SELECT')
                   ORDER BY c.table_schema, c.table_name, c.ordinal_position"""
            )
            tables: dict[tuple[str, str], dict[str, Any]] = {}
            for schema, table, column, kind in await cur.fetchall():
                key = (schema, table)
                if key not in tables:
                    if len(tables) >= MAX_DISCOVER_TABLES:
                        break
                    tables[key] = {"schema": schema, "table": table, "columns": []}
                tables[key]["columns"].append({"name": column, "type": kind})
            return list(tables.values())
    except psycopg.Error as exc:
        raise ConnectionRefused("query_failed", "Could not read the database's tables.") from exc
    finally:
        await conn.close()


def _value(v: Any) -> Any:
    if v is None or isinstance(v, (int, float, str, bool)):
        return v
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (datetime.date, datetime.datetime, datetime.time)):
        return v.isoformat()
    return str(v)[:10_000]


async def import_tables(
    dsn: str,
    address: str,
    picks: list[dict[str, Any]],
    used: set[str] | None = None,
    max_rows: int = MAX_IMPORT_ROWS,
) -> list[TypedTable]:
    """Copy the picked columns of the picked tables (all or nothing). `picks`: [{schema, table, columns}]."""
    available = {(t["schema"], t["table"]): t for t in await discover(dsn, address)}
    conn = await _connect(dsn, address)
    used = set() if used is None else used
    out: list[TypedTable] = []
    try:
        async with conn.transaction():
            await conn.execute("SET TRANSACTION READ ONLY")
            for pick in picks:
                found = available.get((pick["schema"], pick["table"]))
                if found is None:
                    raise ConnectionRefused(
                        "unknown_table", f"Table {pick['schema']}.{pick['table']} is not readable."
                    )
                types = {c["name"]: c["type"] for c in found["columns"]}
                cols = [c for c in pick["columns"] if c in types] or list(types)
                query = sql.SQL("SELECT {} FROM {}.{} LIMIT {}").format(
                    sql.SQL(", ").join(sql.Identifier(c) for c in cols),
                    sql.Identifier(pick["schema"]),
                    sql.Identifier(pick["table"]),
                    sql.Literal(max_rows),
                )
                cur = await conn.execute(query)
                rows = [[_value(v) for v in r] for r in await cur.fetchall()]
                names: set[str] = set()
                columns = [
                    {
                        "name": identifier(c, names),
                        "original": c,
                        "type": "integer"
                        if types[c] in INT_TYPES
                        else "real"
                        if types[c] in REAL_TYPES
                        else "text",
                        "allowed": True,
                    }
                    for c in cols
                ]
                for col_i, c in enumerate(columns):  # keep values consistent with the declared type
                    if c["type"] == "text":
                        for r in rows:
                            if r[col_i] is not None and not isinstance(r[col_i], str):
                                r[col_i] = str(r[col_i])
                out.append(
                    TypedTable(
                        identifier(pick["table"], used, "t"),
                        f"{pick['schema']}.{pick['table']}",
                        columns,
                        rows,
                    )
                )
    except psycopg.Error as exc:
        raise ConnectionRefused("query_failed", "Could not read the selected tables.") from exc
    finally:
        await conn.close()
    return out


async def with_timeout(coro: Any, seconds: float = 60) -> Any:
    try:
        return await asyncio.wait_for(coro, seconds)
    except TimeoutError as exc:
        raise ConnectionRefused("timeout", "The database did not answer in time.") from exc
