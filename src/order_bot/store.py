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
    """A supply order as stored.

    Attributes
    ----------
    id
        The order number shown to people ("Order #17").
    channel
        Slack's id of the channel the order was placed in (the job's
        channel), e.g. "C0123ABCD".
    requested_by
        Slack's id of the person who placed it, e.g. "U0123ABCD".
    text
        What to order, as typed: "20 m cable 3x2.5".
    message_ts
        Slack's id of the bot's message showing the order (a timestamp
        like "1765190000.000100", unique within a channel), or None until
        the bot has posted it. A reaction event names the message it is on
        by this id, which is how a ✅ finds its order.
    status
        Pending until approved, then submitted.
    """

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

    Parameters
    ----------
    path
        The SQLite file, created if missing. The default ":memory:" is a
        database that lives only as long as this object (for tests).
    """

    def __init__(self, path: Path | str = ":memory:") -> None:
        self.db = sqlite3.connect(path, timeout=WRITE_WAIT_SECONDS)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        """Close the database connection; the Store can't be used after."""
        self.db.close()

    def add_order(self, channel: str, requested_by: str, text: str) -> Order:
        """A new pending order.

        Saved before the bot posts it to Slack: a crash in between leaves an
        order nobody saw (harmless), not a message nobody can approve.

        Parameters
        ----------
        channel
            Slack's id of the channel the order was placed in.
        requested_by
            Slack's id of the person placing it.
        text
            What to order, as typed.

        Returns
        -------
        Order
            The saved order, with its new id and no message yet.
        """
        with self.db:
            row = self.db.execute(
                "INSERT INTO orders (channel, requested_by, text) VALUES (?, ?, ?) RETURNING *",
                (channel, requested_by, text),
            ).fetchone()
        return _order(row)

    def record_message(self, order_id: int, message_ts: str) -> None:
        """Remember which Slack message shows the order, so a reaction finds it.

        Fails loudly for an unknown order: better than a ✅ that is later
        ignored without a trace.

        Parameters
        ----------
        order_id
            The order the bot has just posted.
        message_ts
            Slack's id of that message (see `Order.message_ts`).

        Raises
        ------
        KeyError
            If there is no such order.
        """
        with self.db:
            cursor = self.db.execute(
                "UPDATE orders SET message_ts = ? WHERE id = ?", (message_ts, order_id)
            )
        if cursor.rowcount == 0:
            raise KeyError(order_id)

    def order(self, order_id: int) -> Order:
        """The order with this id.

        Parameters
        ----------
        order_id
            The order number.

        Returns
        -------
        Order
            The order as stored now.

        Raises
        ------
        KeyError
            If there is no such order.
        """
        row = self.db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            raise KeyError(order_id)
        return _order(row)

    def order_by_message(self, channel: str, message_ts: str) -> Order | None:
        """The order shown by this Slack message.

        Parameters
        ----------
        channel
            Slack's id of the message's channel.
        message_ts
            Slack's id of the message (see `Order.message_ts`).

        Returns
        -------
        Order or None
            The order, or None if the message shows none (any other
            message in the channel).
        """
        row = self.db.execute(
            "SELECT * FROM orders WHERE channel = ? AND message_ts = ?", (channel, message_ts)
        ).fetchone()
        return None if row is None else _order(row)

    def pending_orders(self) -> list[Order]:
        """Orders still waiting for approval, oldest first.

        Returns
        -------
        list of Order
            Every pending order, including any the bot never managed to
            post (message_ts None).
        """
        rows = self.db.execute(
            "SELECT * FROM orders WHERE status = ? ORDER BY id", (Status.PENDING,)
        ).fetchall()
        return [_order(row) for row in rows]

    def submit_once(self, order_id: int) -> bool:
        """Send the order to the supplier unless it was sent already.

        Claiming and sending are one transaction: both happen or neither.

        Parameters
        ----------
        order_id
            The order to send.

        Returns
        -------
        bool
            True if this call sent it; False if it was sent before (or
            there is no such order).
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

        Safe when several connections claim the same order at once: exactly
        one of them gets True. Private: it must run inside the caller's
        transaction (see below), which only submit_once provides; on its own
        it would leave the change uncommitted and hold SQLite's write lock.

        Parameters
        ----------
        order_id
            The order to claim.

        Returns
        -------
        bool
            True if this call changed it; False if it was not pending
            (already submitted, or no such order).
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
        """What the supplier received, oldest first.

        Returns
        -------
        list of (int, str)
            One (order id, text) pair per order sent.
        """
        rows = self.db.execute("SELECT order_id, text FROM supplier_orders ORDER BY id").fetchall()
        return [(row["order_id"], row["text"]) for row in rows]


def _order(row: sqlite3.Row) -> Order:
    """An Order from a row of the orders table.

    Parameters
    ----------
    row
        A row of the orders table (all columns).

    Returns
    -------
    Order
        The same order as a frozen dataclass.
    """
    # Columns and fields share names; a column the dataclass lacks fails here.
    return Order(**(dict(row) | {"status": Status(row["status"])}))
