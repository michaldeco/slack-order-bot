"""The work the bot does, as plain values: Slack's payloads turned into tasks.

Slack sends large JSON payloads; the worker needs a few fields of each.
Converting at the edge keeps Slack's shapes out of the worker and its tests.

Called tasks, not jobs (renamed 2026-12-08): for an electrical contractor a
"job" is work at a customer's site, with its own Slack channel.
"""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class NewOrder:
    """Someone typed `/order <text>` in a channel.

    Attributes
    ----------
    channel
        Slack's id of the channel (the job's channel).
    user
        Slack's id of the person ordering.
    text
        What to order, as typed after `/order`.
    """

    channel: str
    user: str
    text: str


@dataclass(frozen=True)
class Reaction:
    """Someone added an emoji reaction to a message.

    Attributes
    ----------
    channel
        Slack's id of the message's channel.
    message_ts
        Slack's id of the message (see `Order.message_ts`).
    reaction
        Slack's name of the emoji, without colons: "white_check_mark" for ✅.
    user
        Slack's id of the person who reacted.
    """

    channel: str
    message_ts: str
    reaction: str
    user: str


@dataclass(frozen=True)
class CatchUp:
    """The bot has (re)started: find approvals it missed while it was down.

    Slack retries an event it couldn't deliver only for a few minutes
    (seen in real Slack: a ✅ added while the bot was down arrived again
    about a minute later), so after a longer outage it is gone; but the
    reaction stays on the message. Queued once at startup, before Slack's events: the worker
    re-checks every pending order first, and live events follow in order.
    """


type Task = NewOrder | Reaction | CatchUp
"""Anything the worker handles."""


def order_task(command: dict[str, Any]) -> NewOrder | None:
    """The task for a `/order` slash command.

    Parameters
    ----------
    command
        Slack's slash-command payload: `channel_id`, `user_id`, `text`
        (whatever was typed after the command), and more we don't need.

    Returns
    -------
    NewOrder or None
        The task, or None if nothing was typed after `/order`.
    """
    text = command.get("text", "").strip()
    if not text:
        return None
    return NewOrder(channel=command["channel_id"], user=command["user_id"], text=text)


def reaction_task(event: dict[str, Any]) -> Reaction | None:
    """The task for a `reaction_added` event.

    Parameters
    ----------
    event
        Slack's event, for example::

            {
                "type": "reaction_added",
                "user": "U0123ABCD",
                "reaction": "white_check_mark",
                "item": {"type": "message", "channel": "C0123ABCD", "ts": "1765190000.000100"},
                "event_ts": "1765190042.000300",
            }

        `item` is what was reacted to: a message, or a file or file
        comment (which never show an order).

    Returns
    -------
    Reaction or None
        The task, or None if the reaction is not on a message.
    """
    item = event.get("item")

    if item is None or item.get("type", "") != "message":
        return None

    return Reaction(
        channel=item["channel"],
        message_ts=item["ts"],
        reaction=event["reaction"],
        user=event["user"],
    )
