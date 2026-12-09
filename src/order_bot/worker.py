"""One thread does all the work, one task at a time, in arrival order.

Slack handlers only put tasks on the queue (answering Slack within its 3
seconds); the worker does the slow part. Only the worker uses the database,
so the SQLite connection never crosses threads, and tasks never overlap: an
order is always recorded before a reaction to it is handled.
"""

import logging
import queue
import threading
from concurrent.futures import Future
from pathlib import Path
from typing import Protocol

from order_bot.approval import APPROVAL_REACTION, approval_request, approve
from order_bot.store import Store
from order_bot.tasks import CatchUp, NewOrder, Reaction, Task

logger = logging.getLogger(__name__)


class Slack(Protocol):
    """What the worker needs from Slack: posting messages, reading reactions."""

    def post(self, channel: str, text: str, thread_ts: str | None = None) -> str:
        """Post a message and return its `ts` (Slack's id of the message).

        Parameters
        ----------
        channel
            Slack's id of the channel.
        text
            The message, in Slack's markup (`<@U123>` mentions a person).
        thread_ts
            Reply in the thread of this message; None posts to the channel.
            A Slack thread: the replies collected under one message, not an
            OS thread (the name is Slack's, kept as in its API docs).

        Returns
        -------
        str
            Slack's id of the new message.
        """
        ...

    def reactions(self, channel: str, ts: str) -> dict[str, list[str]]:
        """Who has reacted to a message, and with what.

        Parameters
        ----------
        channel
            Slack's id of the message's channel.
        ts
            Slack's id of the message.

        Returns
        -------
        dict of str to list of str
            Emoji name (e.g. "white_check_mark") to the ids of the people
            who reacted with it; empty if nobody has reacted.
        """
        ...


def handle(store: Store, slack: Slack, task: Task) -> None:
    """Do one task.

    Parameters
    ----------
    store
        The bot's database.
    slack
        Where messages go.
    task
        A new order (save it, post it for approval), a reaction (approve
        the order if it is a first ✅, and reply in its thread), or a
        catch-up after a restart (see `catch_up`).
    """
    match task:
        case NewOrder(channel, user, text):
            order = store.add_order(channel, user, text)
            logger.info("order #%d placed by %s in %s: %r", order.id, user, channel, text)
            ts = slack.post(channel, approval_request(order))
            store.record_message(order.id, ts)
            logger.info("order #%d posted as message %s", order.id, ts)
        case Reaction(channel, message_ts, reaction, user):
            reply = approve(store, channel, message_ts, reaction, user)
            if reply is not None:
                try:
                    slack.post(channel, reply, thread_ts=message_ts)
                except Exception:
                    # Say which side of the commit it failed on: the
                    # supplier has the order, only the confirmation is
                    # missing (re-posting it: docs/PLAN.md, PR 3b).
                    sent = store.order_by_message(channel, message_ts)
                    order_id = sent.id if sent else "?"
                    logger.error("order #%s was sent, but its confirmation failed", order_id)
                    raise
        case CatchUp():
            catch_up(store, slack)


def catch_up(store: Store, slack: Slack) -> None:
    """Approve the pending orders that got a ✅ while the bot was down.

    Re-reads the current state instead of replaying missed events: one call
    per pending order, not a re-read of whole channels (no burst against
    Slack's rate limits after a restart). Each ✅ found goes through the
    same path as a live one, so the exactly-once claim still decides: an
    order approved twice, or approved live while this runs, is sent once.

    Runs on the worker thread like any task, so live tasks wait behind it,
    also while a rate-limited call waits out Slack's Retry-After: arrival
    order is kept, at the cost of a slower first minute after a restart
    (accepted 2026-12-09). If several people reacted while the bot was down,
    the confirmation names the first in Slack's list, which Slack doesn't
    promise is the first to react.

    Parameters
    ----------
    store
        The bot's database.
    slack
        Where reactions are read and confirmations posted.
    """
    orders = store.pending_orders()
    logger.info("catch-up: checking %d pending order(s)", len(orders))
    for order in orders:
        if order.message_ts is None:
            # Saved but never posted (a failed post): nobody could approve
            # it. Re-posting is the next step (docs/PLAN.md, PR 3b).
            logger.warning("catch-up: order #%d was never posted", order.id)
            continue
        try:
            approvers = slack.reactions(order.channel, order.message_ts).get(APPROVAL_REACTION, [])
        except Exception as error:
            # One unreadable message (deleted, the bot removed from the
            # channel) must not stop the catch-up for the other orders. An
            # expected case, so one line; the traceback only at DEBUG.
            logger.warning("catch-up: order #%d could not be checked: %s", order.id, error)
            logger.debug("details", exc_info=True)
            continue
        logger.debug("catch-up: order #%d has ✅ from %s", order.id, approvers or "nobody")
        if not approvers:
            continue
        # The first approver is enough: the order is pending, so the first
        # ✅ claims it and any further one could only fail the claim.
        try:
            handle(
                store,
                slack,
                Reaction(order.channel, order.message_ts, APPROVAL_REACTION, approvers[0]),
            )
        except Exception:
            logger.exception("catch-up: approving order #%d failed", order.id)


class Worker:
    """The thread that does all the work.

    Parameters
    ----------
    db_path
        The SQLite file; the worker opens it in its own thread.
    slack
        Where messages go.
    """

    def __init__(self, db_path: Path | str, slack: Slack) -> None:
        self.db_path = db_path
        self.slack = slack
        self.tasks: queue.Queue[Task] = queue.Queue()
        # Set by the worker thread once its database is open (or failed to).
        self.ready: Future[None] = Future()
        self.thread = threading.Thread(target=self._run, name="worker", daemon=True)

    def start(self) -> None:
        """Start the worker thread, and wait until its database is open.

        Waiting here makes a bad path or missing permissions stop the bot at
        startup with the error, instead of killing the worker thread unseen
        (the bot would look online and do nothing).

        Raises
        ------
        sqlite3.Error
            If the worker thread can't open the database.
        """
        self.thread.start()
        self.ready.result()  # re-raises the thread's error here

    def submit(self, task: Task) -> None:
        """Queue a task; returns at once (safe from any thread).

        Parameters
        ----------
        task
            The work to do.

        Raises
        ------
        queue.ShutDown
            If the worker was stopped: a late task fails loudly instead of
            waiting forever in a queue nobody reads.
        """
        self.tasks.put(task)

    def stop(self) -> None:
        """Finish the tasks queued so far, then stop.

        Call once, after start(): before it, there is no thread to wait for
        and join() raises RuntimeError. Only main() starts and stops the
        worker, so this is documented rather than checked (2026-12-08).
        """
        self.tasks.shutdown()  # no new tasks; the queued ones are still handed out
        self.thread.join()

    def _run(self) -> None:
        """The worker thread: do queued tasks one at a time until stopped.

        Opens the database here, so the SQLite connection is created and
        used in this thread only, and tells start() how that went. Waits on
        the queue while it is empty (no polling: an idle bot costs
        nothing). After stop(), finishes the queued tasks and returns. A task
        that raises is logged and skipped, so one failure can't stop the
        bot.
        """
        try:
            store = Store(self.db_path)
        except BaseException as error:
            self.ready.set_exception(error)
            return
        self.ready.set_result(None)
        try:
            while True:
                try:
                    task = self.tasks.get()
                except queue.ShutDown:  # stopped, and nothing left to do
                    return
                try:
                    handle(store, self.slack, task)
                except Exception:
                    # One failed task (Slack down, a bug) must not kill the
                    # worker: the bot would look online and do nothing.
                    logger.exception("task failed: %s", task)
        finally:
            store.close()
