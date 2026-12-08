"""The Slack side: receive commands and reactions, post messages.

Runs in Socket Mode: the bot opens a connection to Slack and receives
events through it, so it needs no public web address (it runs on a laptop
as well as on a server). Start it with `make run` (tokens from .env).
"""

import logging
import os
from collections.abc import Callable
from typing import Any

from slack_bolt import Ack, App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_sdk import WebClient

from order_bot.tasks import Task, order_task, reaction_task
from order_bot.worker import Worker

DEFAULT_DB = "order-bot.sqlite3"
"""The database file when ORDER_BOT_DB is not set (in the working directory)."""

USAGE = "What should I order? For example: `/order 20 m cable 3x2.5`"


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
        if task is None:
            ack(USAGE)
            return
        ack()
        submit(task)

    @app.event("reaction_added")
    def on_reaction(event: dict[str, Any]) -> None:
        """A reaction on any message the bot can see: queue it.

        Every reaction comes here, not only ✅; the worker decides what
        approves an order. bolt acknowledges events itself.
        """
        task = reaction_task(event)
        if task is not None:
            submit(task)


def main() -> None:
    """Run the bot until Ctrl+C, then shut down without losing queued work.

    On Ctrl+C the Slack connection closes first (no new events), then the
    worker finishes the tasks already queued.
    """
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    app = App(token=os.environ["SLACK_BOT_TOKEN"])
    worker = Worker(os.environ.get("ORDER_BOT_DB", DEFAULT_DB), SlackPoster(app.client))
    register(app, worker.submit)
    worker.start()
    handler = SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"])
    try:
        handler.start()  # blocks until Ctrl+C
    finally:
        handler.close()
        worker.stop()
