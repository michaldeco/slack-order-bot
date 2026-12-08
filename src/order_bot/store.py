"""Orders and the fake supplier, in one SQLite file.

The supplier is a stand-in: a table of what was sent to it. Keeping it in
the same file lets claiming an order and sending it be one transaction, so
"sent exactly once" holds even if the bot crashes in between. A real
supplier's API can't join that transaction; see docs/PLAN.md.
"""

import sqlite3
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

WRITE_WAIT_SECONDS = 5.0
"""How long a connection waits for another's write to finish before failing."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY,
    channel TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    text TEXT NOT NULL,
    -- Slack's id of the bot's message showing the order; NULL until posted.
    message_ts TEXT,
    -- The workflow state; supplier_orders below is what was actually sent.
    -- Kept apart on purpose: with a real supplier, "claimed" comes before
    -- "sent" (an outbox, docs/PLAN.md).
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'submitted')),
    UNIQUE (channel, message_ts)
);
-- What the supplier received, in the order it arrived (id). UNIQUE is a
-- second safety net: a second row for the same order fails instead of
-- ordering twice. (Not order_id INTEGER PRIMARY KEY: that would make it the
-- rowid, and rows would sort by order number, not by arrival.)
CREATE TABLE IF NOT EXISTS supplier_orders (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL UNIQUE REFERENCES orders (id),
    text TEXT NOT NULL,
    received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class Status(StrEnum):
    """Where an order is: waiting for approval, or sent to the supplier."""

    PENDING = "pending"
    SUBMITTED = "submitted"


@dataclass(frozen=True)
class Order:
    """A supply order as stored."""

    id: int
    channel: str
    requested_by: str
    text: str
    message_ts: str | None
    status: Status


class Store:
    """The bot's database: orders and the fake supplier.

    Several Store objects may open the same file (one per thread or
    process); SQLite lets one of them write at a time.
    """

    def __init__(self, path: Path | str = ":memory:") -> None:
        self.db = sqlite3.connect(path, timeout=WRITE_WAIT_SECONDS)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def add_order(self, channel: str, requested_by: str, text: str) -> Order:
        """A new pending order.

        Saved before the bot posts it to Slack: a crash in between leaves an
        order nobody saw (harmless), not a message nobody can approve.
        """
        with self.db:
            row = self.db.execute(
                "INSERT INTO orders (channel, requested_by, text) VALUES (?, ?, ?) RETURNING *",
                (channel, requested_by, text),
            ).fetchone()
        return _order(row)

    def record_message(self, order_id: int, message_ts: str) -> None:
        """Remember which Slack message shows the order, so a reaction finds it.

        KeyError if there is no such order: failing loudly here beats a ✅
        that is later ignored without a trace.
        """
        with self.db:
            cursor = self.db.execute(
                "UPDATE orders SET message_ts = ? WHERE id = ?", (message_ts, order_id)
            )
        if cursor.rowcount == 0:
            raise KeyError(order_id)

    def order(self, order_id: int) -> Order:
        """The order with this id; KeyError if there is none."""
        row = self.db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            raise KeyError(order_id)
        return _order(row)

    def order_by_message(self, channel: str, message_ts: str) -> Order | None:
        """The order shown by this Slack message, or None if it shows none."""
        row = self.db.execute(
            "SELECT * FROM orders WHERE channel = ? AND message_ts = ?", (channel, message_ts)
        ).fetchone()
        return None if row is None else _order(row)

    def submit_once(self, order_id: int) -> bool:
        """Send the order to the supplier unless it was sent already.

        True if this call sent it. Claiming and sending are one transaction:
        both happen or neither.
        """
        with self.db:
            if not self._claim(order_id):
                return False
            self.db.execute(
                "INSERT INTO supplier_orders (order_id, text) SELECT id, text FROM orders"
                " WHERE id = ?",
                (order_id,),
            )
        return True

    def _claim(self, order_id: int) -> bool:
        """Mark a pending order submitted.

        True if this call changed it; False if it was not pending (already
        submitted, or no such order). Safe when several connections claim
        the same order at once: exactly one of them gets True. Private: it
        must run inside the caller's transaction (see below), which only
        submit_once provides; on its own it would leave the change
        uncommitted and hold SQLite's write lock.
        """
        # One statement, not "read the status, then update it": two workers
        # can both read "pending" before either writes, and both would
        # submit. No commit here (no `with self.db:`): the caller's
        # transaction must cover the claim and whatever follows it, or a
        # failure after the claim leaves an order claimed but never sent.
        cursor = self.db.execute(
            "UPDATE orders SET status = ? WHERE id = ? AND status = ?",
            (Status.SUBMITTED, order_id, Status.PENDING),
        )
        return cursor.rowcount > 0

    def supplier_orders(self) -> list[tuple[int, str]]:
        """What the supplier received: (order id, text), oldest first."""
        rows = self.db.execute("SELECT order_id, text FROM supplier_orders ORDER BY id").fetchall()
        return [(row["order_id"], row["text"]) for row in rows]


def _order(row: sqlite3.Row) -> Order:
    # Columns and fields share names; a column the dataclass lacks fails here.
    return Order(**(dict(row) | {"status": Status(row["status"])}))
