"""Approving orders: the bot's logic, with no Slack in it.

The Slack layer (PR 2) turns a reaction event into a call here and posts
the reply it returns. Keeping Slack out makes every case testable in
seconds: a resent event, two people approving at once, a restart.
"""

from order_bot.store import Store

APPROVAL_REACTION = "white_check_mark"
"""Slack's name for the ✅ emoji: the reaction that approves an order."""


def approve(store: Store, channel: str, message_ts: str, reaction: str, user: str) -> str | None:
    """A reaction added to a message: the reply to post in its thread, or None.

    Only a ✅ on an order's message approves it, and only the first approval
    sends it to the supplier. Every repeat returns None, so the bot stays
    silent: Slack sending the event again, a second person approving, the
    bot re-reading the history after a restart.
    """
    if reaction != APPROVAL_REACTION:
        return None
    order = store.order_by_message(channel, message_ts)
    if order is None or not store.submit_once(order.id):
        return None
    return f"Order #{order.id} sent to the supplier (approved by <@{user}>)."
