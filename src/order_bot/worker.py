"""One thread does all the work, one job at a time, in arrival order.

Slack handlers only put jobs on the queue (answering Slack within its 3
seconds); the worker does the slow part. Only the worker uses the database,
so the SQLite connection never crosses threads, and jobs never overlap: an
order is always recorded before a reaction to it is handled.
"""

import logging
import queue
import threading
from concurrent.futures import Future
from pathlib import Path
from typing import Protocol

from order_bot.approval import approval_request, approve
from order_bot.jobs import Job, NewOrder, Reaction
from order_bot.store import Store

logger = logging.getLogger(__name__)


class Slack(Protocol):
    """What the worker needs from Slack: posting a message."""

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

        Returns
        -------
        str
            Slack's id of the new message.
        """
        ...


def handle(store: Store, slack: Slack, job: Job) -> None:
    """Do one job.

    Parameters
    ----------
    store
        The bot's database.
    slack
        Where messages go.
    job
        A new order (save it, post it for approval) or a reaction (approve
        the order if it is a first ✅, and reply in its thread).
    """
    match job:
        case NewOrder(channel, user, text):
            order = store.add_order(channel, user, text)
            ts = slack.post(channel, approval_request(order))
            store.record_message(order.id, ts)
        case Reaction(channel, message_ts, reaction, user):
            reply = approve(store, channel, message_ts, reaction, user)
            if reply is not None:
                slack.post(channel, reply, thread_ts=message_ts)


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
        self.jobs: queue.Queue[Job] = queue.Queue()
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

    def submit(self, job: Job) -> None:
        """Queue a job; returns at once (safe from any thread).

        Parameters
        ----------
        job
            The work to do.

        Raises
        ------
        queue.ShutDown
            If the worker was stopped: a late job fails loudly instead of
            waiting forever in a queue nobody reads.
        """
        self.jobs.put(job)

    def stop(self) -> None:
        """Finish the jobs queued so far, then stop.

        Call once, after start(): before it, there is no thread to wait for
        and join() raises RuntimeError. Only main() starts and stops the
        worker, so this is documented rather than checked (2026-12-08).
        """
        self.jobs.shutdown()  # no new jobs; the queued ones are still handed out
        self.thread.join()

    def _run(self) -> None:
        """The worker thread: do queued jobs one at a time until stopped.

        Opens the database here, so the SQLite connection is created and
        used in this thread only, and tells start() how that went. Waits on
        the queue while it is empty (no polling: an idle bot costs
        nothing). After stop(), finishes the queued jobs and returns. A job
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
                    job = self.jobs.get()
                except queue.ShutDown:  # stopped, and nothing left to do
                    return
                try:
                    handle(store, self.slack, job)
                except Exception:
                    # One failed job (Slack down, a bug) must not kill the
                    # worker: the bot would look online and do nothing.
                    logger.exception("job failed: %s", job)
        finally:
            store.close()
