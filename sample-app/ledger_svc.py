"""`ledger-svc`: the only declared writer of payments. Owns the `payments`
table in `postgres`, creates it on start, inserts and reads payments."""

import os
import sys
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import telemetry
from common import JsonHandler, payment_id_from_path, serve

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS payments (
    payment_id      uuid PRIMARY KEY,
    idempotency_key text NOT NULL UNIQUE,
    from_account    text NOT NULL,
    to_account      text NOT NULL,
    amount_cents    bigint NOT NULL CHECK (amount_cents > 0),
    created_at      timestamptz NOT NULL DEFAULT now(),
    synthetic       boolean NOT NULL DEFAULT false
)
"""

COLUMNS = "payment_id, idempotency_key, from_account, to_account, amount_cents, created_at, synthetic, status"

# Idempotent on idempotency_key: a retried insert returns the original row,
# so no second row exists even if the cache in front lost its claim.
INSERT = f"""
WITH inserted AS (
    INSERT INTO payments (payment_id, idempotency_key, from_account, to_account, amount_cents, synthetic, status)
    VALUES (%s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (idempotency_key) DO NOTHING
    RETURNING {COLUMNS}
)
SELECT {COLUMNS} FROM inserted
UNION ALL
SELECT {COLUMNS} FROM payments WHERE idempotency_key = %s
LIMIT 1
"""  # noqa: S608 - only the COLUMNS constant is interpolated; values are bound with %s

BALANCE = """SELECT COALESCE(SUM(CASE WHEN to_account = %s THEN amount_cents ELSE 0 END
          - CASE WHEN from_account = %s THEN amount_cents ELSE 0 END), 0)
          FROM payments WHERE status = 'settled' AND (%s OR NOT synthetic)"""

SELECT_ONE = f"SELECT {COLUMNS} FROM payments WHERE payment_id = %s"  # noqa: S608 - only the COLUMNS constant is interpolated; values are bound with %s
SELECT_BY_KEY = f"SELECT {COLUMNS} FROM payments WHERE idempotency_key = %s"  # noqa: S608 - only the COLUMNS constant is interpolated; values are bound with %s


class StoreError(Exception):
    """The database could not be reached or the statement failed."""


def _row(values):
    payment_id, key, from_account, to_account, amount, created_at, synthetic, status = values
    return {
        "payment_id": str(payment_id),
        "idempotency_key": key,
        "from_account": from_account,
        "to_account": to_account,
        "amount_cents": int(amount),
        "created_at": created_at.isoformat(),
        "synthetic": synthetic,
        "status": status,
    }


class PostgresStore:
    def __init__(self, dsn):
        self.dsn = dsn

    def _peer(self):
        from psycopg.conninfo import conninfo_to_dict

        peer = conninfo_to_dict(self.dsn)
        return peer.get("host", "localhost"), peer.get("port", 5432)

    def _run(self, sql, params=()):
        import psycopg

        try:
            with (
                telemetry.dependency_span("postgresql", *self._peer()),
                psycopg.connect(self.dsn, connect_timeout=5) as conn,
            ):
                cursor = conn.execute(sql, params)
                return cursor.fetchone() if cursor.description else None
        except psycopg.Error as error:
            raise StoreError(str(error)) from error

    def create_table(self):
        import psycopg

        try:
            with psycopg.connect(self.dsn, connect_timeout=5) as conn:
                conn.execute("SELECT pg_advisory_xact_lock(7265636, 1)")
                conn.execute(CREATE_TABLE)
                conn.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS synthetic boolean NOT NULL DEFAULT false")
                conn.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'settled'")
        except psycopg.Error as error:
            raise StoreError(str(error)) from error

    def insert(self, payment):
        new_id = uuid.uuid4()
        values = self._run(
            INSERT,
            (
                new_id,
                payment["idempotency_key"],
                payment["from_account"],
                payment["to_account"],
                payment["amount_cents"],
                payment.get("synthetic", False),
                payment.get("status", "settled"),
                payment["idempotency_key"],
            ),
        )
        if values is None:
            # A concurrent insert of the same key committed after our snapshot.
            values = self._run(SELECT_BY_KEY, (payment["idempotency_key"],))
        if values is None:
            raise StoreError("insert returned no row")
        return _row(values)

    def pending(self):
        import psycopg

        try:
            with (
                telemetry.dependency_span("postgresql", *self._peer()),
                psycopg.connect(self.dsn, connect_timeout=5) as conn,
            ):
                return [
                    _row(row)
                    for row in conn.execute(
                        f"SELECT {COLUMNS} FROM payments WHERE status = 'pending_authorization' ORDER BY created_at LIMIT 100"  # noqa: S608 - only the COLUMNS constant is interpolated; values are bound with %s
                    ).fetchall()
                ]
        except psycopg.Error as error:
            raise StoreError(str(error)) from error

    def settle(self, payment_id):
        values = self._run(
            f"UPDATE payments SET status = 'settled' WHERE payment_id = %s AND status = 'pending_authorization' RETURNING {COLUMNS}",  # noqa: S608 - only the COLUMNS constant is interpolated; values are bound with %s
            (uuid.UUID(payment_id),),
        )
        return _row(values) if values else self.get(payment_id)

    def get_by_key(self, key):
        values = self._run(SELECT_BY_KEY, (key,))
        return None if values is None else _row(values)

    def balance(self, account):
        return int(self._run(BALANCE, (account, account, account.startswith("synthetic-")))[0])

    def get(self, payment_id):
        values = self._run(SELECT_ONE, (uuid.UUID(payment_id),))
        return None if values is None else _row(values)


def _valid(body):
    if not isinstance(body, dict):
        return False
    for field in ("idempotency_key", "from_account", "to_account"):
        if not isinstance(body.get(field), str) or not body[field]:
            return False
    amount = body.get("amount_cents")
    return isinstance(amount, int) and not isinstance(amount, bool) and amount > 0


def make_handler(store):
    class Handler(JsonHandler):
        def do_GET(self):
            if self.path == "/health":
                self.send_health()
                return
            parsed = urlsplit(self.path)
            if parsed.path == "/v2/pending-payments":
                try:
                    self.send_json(200, {"payments": store.pending()})
                except StoreError:
                    self.send_json(503, {"error": "postgres unavailable"})
                return
            if parsed.path == "/balance":
                query = parse_qs(parsed.query, keep_blank_values=True)
                accounts = query.get("account", ["synthetic-balance"])
                if len(accounts) != 1 or not accounts[0]:
                    self.send_json(400, {"error": "account must be non-empty"})
                    return
                try:
                    balance = store.balance(accounts[0])
                except StoreError:
                    self.send_json(503, {"error": "postgres unavailable"})
                    return
                self.send_json(200, {"account": accounts[0], "balance_cents": balance})
                return
            if parsed.path == "/payments-by-key":
                key = parse_qs(parsed.query).get("key", [""])[0]
                try:
                    row = store.get_by_key(key)
                except StoreError:
                    self.send_json(503, {"error": "postgres unavailable"})
                    return
                self.send_json(200, row) if row else self.not_found()
                return
            payment_id = payment_id_from_path(self.path)
            try:
                payment_id = str(uuid.UUID(payment_id or ""))
            except ValueError:
                self.not_found()
                return
            try:
                row = store.get(payment_id)
            except StoreError:
                self.send_json(503, {"error": "postgres unavailable"})
                return
            if row is None:
                self.not_found()
            else:
                self.send_json(200, row)

        def do_POST(self):
            if self.path.startswith("/v2/settle/"):
                try:
                    row = store.settle(self.path.removeprefix("/v2/settle/"))
                except (StoreError, ValueError):
                    self.send_json(503, {"error": "postgres unavailable"})
                    return
                self.send_json(200, row) if row else self.not_found()
                return
            if self.path not in ("/payments", "/synthetic-payments", "/v2/payments", "/v2/synthetic-payments"):
                self.not_found()
                return
            body = self.read_json()
            if not _valid(body):
                self.send_json(400, {"error": "invalid payment"})
                return
            synthetic = self.path.endswith("/synthetic-payments")
            if synthetic and (
                self.headers.get("x-recoverable-synthetic") != "true"
                or not all(body[f].startswith("synthetic-") for f in ("from_account", "to_account"))
            ):
                self.send_json(400, {"error": "invalid synthetic payment"})
                return
            if not synthetic and any(body[f].startswith("synthetic-") for f in ("from_account", "to_account")):
                self.send_json(400, {"error": "synthetic marker required"})
                return
            if self.path.startswith("/v2/"):
                if body.get("status") not in ("settled", "pending_authorization"):
                    self.send_json(400, {"error": "invalid status"})
                    return
            else:
                body["status"] = "settled"
            body["synthetic"] = synthetic
            try:
                row = store.insert(body)
            except StoreError:
                self.send_json(503, {"error": "postgres unavailable"})
                return
            self.send_json(201, row)

    return Handler


def main():
    telemetry.initialize("ledger-svc")
    store = PostgresStore(os.environ["DATABASE_URL"])
    while True:
        try:
            store.create_table()
            break
        except StoreError as error:
            print(f"waiting for postgres: {error}", file=sys.stderr, flush=True)
            time.sleep(5)
    serve(make_handler(store))


if __name__ == "__main__":
    main()
