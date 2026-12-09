"""The Slack side: receive commands and reactions, post messages.

Runs in Socket Mode: the bot opens a connection to Slack and receives
events through it, so it needs no public web address (it runs on a laptop
as well as on a server). Start it with `make run` (tokens from .env).
"""

import logging
import os
import queue
import signal
from collections.abc import Callable
from typing import Any

from slack_bolt import Ack, App, BoltRequest
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_sdk import WebClient
from slack_sdk.http_retry.builtin_handlers import RateLimitErrorRetryHandler

from order_bot.tasks import CatchUp, Task, order_task, reaction_task
from order_bot.worker import Worker

DEFAULT_DB = "order-bot.sqlite3"
"""The database file when ORDER_BOT_DB is not set (in the working directory)."""

RATE_LIMIT_RETRIES = 3
"""How often a call Slack refused with "slow down" (HTTP 429) is retried.

Each retry first waits as long as Slack's Retry-After header says. The
worker does one call at a time, so waiting delays the queue, never floods.
"""

USAGE = "What should I order? For example: `/order 20 m cable 3x2.5`"
RESTARTING = "The bot is restarting, please try again in a minute."

logger = logging.getLogger(__name__)


class SlackPoster:
    """Posts messages with Slack's Web API (the worker's `Slack`).

    Parameters
    ----------
    client
        Slack's API client, signed in with the bot token.
    """

    def __init__(self, client: WebClient) -> None:
        self.client = client

    def post(self, channel: str, text: str, thread_ts: str | None = None) -> str:
        """Post a message and return its `ts` (see `Slack.post`).

        Parameters
        ----------
        channel
            Slack's id of the channel.
        text
            The message.
        thread_ts
            Reply in the thread of this message (a Slack thread, see
            `Slack.post`); None posts to the channel.

        Returns
        -------
        str
            Slack's id of the new message.
        """
        response = self.client.chat_postMessage(channel=channel, text=text, thread_ts=thread_ts)
        return response["ts"]

    def reactions(self, channel: str, ts: str) -> dict[str, list[str]]:
        """Who has reacted to a message, and with what (see `Slack.reactions`).

        Example
        -------
         {
             "ok": True,
             "type": "message",
             "channel": "C0123ABCD",
             "message": {
                 "type": "message",
                 "text": "Order #3: cable ...",
                 "ts": "1765190000.000100",
                 "reactions": [
                     {"name": "white_check_mark", "users": ["U1", "U2"], "count": 2},
                     {"name": "eyes", "users": ["U3"], "count": 1},
                 ],
             },
         }

        Parameters
        ----------
        channel
            Slack's id of the message's channel.
        ts
            Slack's id of the message.

        Returns
        -------
        dict of str to list of str
            Emoji name to the ids of the people who reacted with it.
        """
        # full=True: without it, Slack may cut the list of people short.
        response = self.client.reactions_get(channel=channel, timestamp=ts, full=True)

        # A message nobody has reacted to has no "reactions" key at all.
        reactions_map = {
            item["name"]: item["users"] for item in response["message"].get("reactions", [])
        }

        return reactions_map


def register(app: App, submit: Callable[[Task], None]) -> None:
    """Connect Slack's events to the queue.

    The handlers only turn a payload into a task and queue it, which takes
    microseconds; Slack gets its acknowledgement well within 3 seconds and
    has no reason to send the event again.

    Parameters
    ----------
    app
        The bolt app receiving Slack's events.
    submit
        Where tasks go: the worker's queue.
    """

    @app.command("/order")
    def on_order(ack: Ack, command: dict[str, Any]) -> None:
        """`/order <text>`: queue a new order, or explain the command if empty.

        Slack requires ack() within 3 seconds for every slash command; the
        text given to it is shown only to the person who typed the command.
        """
        task = order_task(command)
        logger.debug(
            "/order from %s in %s: %r",
            command["user_id"],
            command["channel_id"],
            command.get("text", ""),
        )
        if task is None:
            ack(USAGE)
            return
        # Queue first, then acknowledge: Slack never stores a command, so
        # one acknowledged and then lost would be lost for good.
        try:
            submit(task)
        except queue.ShutDown:
            ack(RESTARTING)
            return
        ack()

    @app.event("reaction_added")
    def on_reaction(event: dict[str, Any], request: BoltRequest) -> None:
        """A reaction on any message the bot can see: queue it.

        Every reaction comes here, not only ✅; the worker decides what
        approves an order. bolt acknowledges events itself. Slack resends
        an event it couldn't deliver (the bot was down) for a few minutes,
        so the same reaction may arrive twice, or after the catch-up has
        handled it; the claim on the order makes that harmless.
        """
        task = reaction_task(event)
        ts = event["item"].get("ts")  # files have none
        # Slack's retry counter; bolt copies it into this header in Socket Mode too.
        # Socket Mode sends "0" on the first delivery too (seen in real
        # Slack, 2026-12-09); only 1 or more means a resend.
        retry = int(request.headers.get("x-slack-retry-num", ["0"])[0])
        resent = f" (resent by Slack, retry {retry})" if retry else ""
        logger.debug("reaction %s by %s on %s%s", event["reaction"], event["user"], ts, resent)
        if task is None:
            return
        try:
            submit(task)
        except queue.ShutDown:
            # The reaction stays on the message: the catch-up after the
            # restart finds it.
            logger.warning("reaction during shutdown, left for the catch-up: %s", task)


def required_env(name: str) -> str:
    """The value of a required environment variable.

    Parameters
    ----------
    name
        The variable, e.g. "SLACK_BOT_TOKEN".

    Returns
    -------
    str
        Its value.

    Raises
    ------
    SystemExit
        If it is not set or empty: stops the bot with a hint, before
        anything has started.
    """
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} is not set: copy .env.example to .env and fill it in (README).")
    return value


def main() -> None:
    """Run the bot until Ctrl+C or SIGTERM, then shut down cleanly.

    Shutting down: the Slack connection closes first (no new events), then
    the worker finishes the tasks already queued. A command arriving
    meanwhile is answered "restarting, try again"; a reaction is left for
    the catch-up after the restart, which runs first thing on every start.
    """
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # LOG_LEVEL=DEBUG shows every event and why it was ignored, for our
    # package only: Slack's libraries at DEBUG log whole requests.
    logging.getLogger("order_bot").setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
    bot_token, app_token = required_env("SLACK_BOT_TOKEN"), required_env("SLACK_APP_TOKEN")
    app = App(token=bot_token)
    app.client.retry_handlers.append(RateLimitErrorRetryHandler(max_retry_count=RATE_LIMIT_RETRIES))
    worker = Worker(os.environ.get("ORDER_BOT_DB", DEFAULT_DB), SlackPoster(app.client))
    register(app, worker.submit)
    handler = SocketModeHandler(app, app_token)
    # systemd, kill and docker stop send SIGTERM: shut down as for Ctrl+C.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    worker.start()
    # Before connecting to Slack: the catch-up is the first task, so live
    # events queue behind it and run in order.
    worker.submit(CatchUp())
    try:
        handler.start()  # blocks until Ctrl+C or SIGTERM
    except KeyboardInterrupt:
        pass  # the normal way to stop: no traceback
    finally:
        # Finishing takes milliseconds; a second Ctrl+C now could cut a task
        # in half (an order posted, its message id not saved), so ignore it.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        logger.info("stopping: finishing queued tasks (Ctrl+C is ignored now)")
        handler.close()
        worker.stop()
