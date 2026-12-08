"""`ledger-svc`: the only declared writer of payments. Owns the `payments`
table in `postgres`, creates it on start, inserts and reads payments."""
import os
import sys
import time
import uuid

from common import JsonHandler, payment_id_from_path, serve

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS payments (
    payment_id      uuid PRIMARY KEY,
    idempotency_key text NOT NULL UNIQUE,
    from_account    text NOT NULL,
    to_account      text NOT NULL,
    amount_cents    bigint NOT NULL CHECK (amount_cents > 0),
    created_at      timestamptz NOT NULL DEFAULT now()
)
"""

COLUMNS = "payment_id, idempotency_key, from_account, to_account, amount_cents, created_at"

# Idempotent on idempotency_key: a retried insert returns the original row,
# so no second row exists even if the cache in front lost its claim.
INSERT = f"""
WITH inserted AS (
    INSERT INTO payments (payment_id, idempotency_key, from_account, to_account, amount_cents)
    VALUES (%s, %s, %s, %s, %s)
    ON CONFLICT (idempotency_key) DO NOTHING
    RETURNING {COLUMNS}
)
SELECT {COLUMNS} FROM inserted
UNION ALL
SELECT {COLUMNS} FROM payments WHERE idempotency_key = %s
LIMIT 1
"""

SELECT_ONE = f"SELECT {COLUMNS} FROM payments WHERE payment_id = %s"
SELECT_BY_KEY = f"SELECT {COLUMNS} FROM payments WHERE idempotency_key = %s"


class StoreError(Exception):
    """The database could not be reached or the statement failed."""


def _row(values):
    payment_id, key, from_account, to_account, amount, created_at = values
    return {
        "payment_id": str(payment_id),
        "idempotency_key": key,
        "from_account": from_account,
        "to_account": to_account,
        "amount_cents": int(amount),
        "created_at": created_at.isoformat(),
    }


class PostgresStore:
    def __init__(self, dsn):
        self.dsn = dsn

    def _run(self, sql, params=()):
        import psycopg

        try:
            with psycopg.connect(self.dsn, connect_timeout=5) as conn:
                cursor = conn.execute(sql, params)
                return cursor.fetchone() if cursor.description else None
        except psycopg.Error as error:
            raise StoreError(str(error)) from error

    def create_table(self):
        self._run(CREATE_TABLE)

    def insert(self, payment):
        new_id = uuid.uuid4()
        values = self._run(INSERT, (
            new_id, payment["idempotency_key"], payment["from_account"],
            payment["to_account"], payment["amount_cents"], payment["idempotency_key"],
        ))
        if values is None:
            # A concurrent insert of the same key committed after our snapshot.
            values = self._run(SELECT_BY_KEY, (payment["idempotency_key"],))
        if values is None:
            raise StoreError("insert returned no row")
        return _row(values)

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
            if self.path != "/payments":
                self.not_found()
                return
            body = self.read_json()
            if not _valid(body):
                self.send_json(400, {"error": "invalid payment"})
                return
            try:
                row = store.insert(body)
            except StoreError:
                self.send_json(503, {"error": "postgres unavailable"})
                return
            self.send_json(201, row)

    return Handler


def main():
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
