"""Optional PostgreSQL migration and locking checks against a disposable database."""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.support.sample_app import load

ledger = load("ledger_svc")

pytestmark = pytest.mark.p2


@pytest.fixture
def scoped():
    """A fresh schema holding one pre-`synthetic` legacy row (9 cents, a to b), migrated by two
    concurrent `create_table` calls. Yields the schema-scoped DSN; drops the schema afterwards."""
    dsn = os.environ.get("RECOVERABLE_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("set RECOVERABLE_TEST_POSTGRES_DSN to a disposable PostgreSQL database")
    psycopg = pytest.importorskip("psycopg")
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    schema = "balance_test_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {} ").format(sql.Identifier(schema)))
    scoped = make_conninfo(dsn, options=f"-c search_path={schema}")
    try:
        with psycopg.connect(scoped) as conn:
            conn.execute(ledger.CREATE_TABLE.replace(",\n    synthetic       boolean NOT NULL DEFAULT false", ""))
            conn.execute(
                "INSERT INTO payments (payment_id, idempotency_key, from_account, to_account, amount_cents) VALUES (%s, %s, %s, %s, %s)",
                (uuid.uuid4(), "legacy", "a", "b", 9),
            )
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: ledger.PostgresStore(scoped).create_table(), range(2)))
        yield scoped
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.mark.covers("1.6:AC-3")
def test_postgres_concurrent_migration_preserves_legacy_rows(scoped):
    legacy = ledger.PostgresStore(scoped).get_by_key("legacy")
    assert legacy["synthetic"] is False
    assert legacy["status"] == "settled"


@pytest.mark.covers("1.6:AC-2")
def test_postgres_synthetic_payments_are_not_in_the_balance(scoped):
    import psycopg

    with psycopg.connect(scoped) as conn:
        conn.execute(
            "INSERT INTO payments (payment_id, idempotency_key, from_account, to_account, amount_cents, synthetic) VALUES (%s, %s, %s, %s, %s, true)",
            (uuid.uuid4(), "synthetic", "synthetic-a", "b", 100),
        )
    assert ledger.PostgresStore(scoped).balance("b") == 9


@pytest.mark.covers("1.7:AC-2")
def test_postgres_pending_payments_are_not_in_the_balance(scoped):
    store = ledger.PostgresStore(scoped)
    store.insert(
        {
            "idempotency_key": "pending",
            "from_account": "a",
            "to_account": "b",
            "amount_cents": 7,
            "status": "pending_authorization",
        }
    )
    assert store.balance("b") == 9


@pytest.mark.covers("1.7:AC-2")
def test_postgres_concurrent_settle_counts_the_payment_once(scoped):
    store = ledger.PostgresStore(scoped)
    pending = store.insert(
        {
            "idempotency_key": "pending",
            "from_account": "a",
            "to_account": "b",
            "amount_cents": 7,
            "status": "pending_authorization",
        }
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lambda _: store.settle(pending["payment_id"]), range(4)))
    assert [row["status"] for row in rows] == ["settled"] * 4
    assert store.balance("b") == 16
