"""Approving orders: the bot's logic, with no Slack in it.

The Slack layer (PR 2) turns a reaction event into a call here and posts
the reply it returns. Keeping Slack out makes every case testable in
seconds: a resent event, two people approving at once, a restart.
"""

import logging

from order_bot.store import Order, Store

logger = logging.getLogger(__name__)

APPROVAL_REACTION = "white_check_mark"
"""Slack's name for the ✅ emoji: the reaction that approves an order."""


def slack_escaped(text: str) -> str:
    """Text shown as typed in a Slack message, never as Slack's markup.

    Slack reads `<...>` as mentions and links: `<!channel>` in a message
    notifies the whole channel. Its message format reserves three
    characters, replaced by their escapes. Tested in real Slack on
    2026-12-08: an order "<!channel> test" pinged the channel.

    Parameters
    ----------
    text
        Text someone typed (e.g. an order).

    Returns
    -------
    str
        The same text with &, < and > escaped.

    Examples
    --------
    >>> slack_escaped("<!channel> 3 m cable & plugs")
    '&lt;!channel&gt; 3 m cable &amp; plugs'
    """
    # & first: escaping it last would escape the & of "&lt;" again.
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def approval_request(order: Order) -> str:
    """The message showing a new order and asking for approval.

    Parameters
    ----------
    order
        The order just placed.

    Returns
    -------
    str
        The text the bot posts in the order's channel ("<@U123>" is how
        Slack writes a mention of that person).
    """
    return (
        f"Order #{order.id}: {slack_escaped(order.text)} (requested by <@{order.requested_by}>)."
        " React with ✅ to approve."
    )


def approve(store: Store, channel: str, message_ts: str, reaction: str, user: str) -> str | None:
    """A reaction added to a message: the reply to post in its thread, or None.

    Only a ✅ on an order's message approves it, and only the first approval
    sends it to the supplier. Every repeat returns None, so the bot stays
    silent: Slack sending the event again, a second person approving, the
    catch-up after a restart finding a ✅ that was already handled.

    Parameters
    ----------
    store
        The bot's database.
    channel
        Slack's id of the channel of the message reacted to.
    message_ts
        Slack's id of the message reacted to (see `Order.message_ts`).
    reaction
        Slack's name of the emoji, without colons: "white_check_mark" for ✅.
    user
        Slack's id of the person who reacted.

    Returns
    -------
    str or None
        The reply to post in the order's thread ("<@U123>" is how Slack
        writes a mention of that person), or None: post nothing.
    """
    # Every way out is logged with its reason: "the bot ignored my ✅"
    # can then be answered from the log, without reading code.
    if reaction != APPROVAL_REACTION:
        logger.debug("reaction %s on %s ignored: not ✅", reaction, message_ts)
        return None
    order = store.order_by_message(channel, message_ts)
    if order is None:
        logger.debug("✅ on %s ignored: no order shows this message", message_ts)
        return None
    if not store.submit_once(order.id):
        logger.debug("✅ on order #%d ignored: already submitted", order.id)
        return None
    logger.info("order #%d approved by %s, sent to the supplier", order.id, user)
    return f"Order #{order.id} sent to the supplier (approved by <@{user}>)."
