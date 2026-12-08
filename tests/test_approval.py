import pytest

from order_bot.approval import APPROVAL_REACTION, approve
from order_bot.store import Status

MESSAGE = "1765190000.000100"
"""Slack's id of the bot's message showing the order (see Order.message_ts)."""
OTHER_MESSAGE = "1765190999.000200"


@pytest.fixture
def order(store):
    order = store.add_order("C1", "U1", "20 m cable 3x2.5")
    store.record_message(order.id, MESSAGE)
    return order


def test_approval_sends_the_order_and_replies(store, order):
    reply = approve(store, "C1", MESSAGE, APPROVAL_REACTION, "U2")
    assert reply == f"Order #{order.id} sent to the supplier (approved by <@U2>)."
    assert store.supplier_orders() == [(order.id, "20 m cable 3x2.5")]
    assert store.order(order.id).status is Status.SUBMITTED


@pytest.mark.parametrize(
    "second_user",
    [
        # Slack sends an event again when the bot doesn't acknowledge it in 3 s.
        pytest.param("U2", id="the same event twice"),
        pytest.param("U3", id="a second approver"),
    ],
)
def test_a_repeated_approval_sends_nothing(store, order, second_user):
    assert approve(store, "C1", MESSAGE, APPROVAL_REACTION, "U2")
    assert approve(store, "C1", MESSAGE, APPROVAL_REACTION, second_user) is None
    assert len(store.supplier_orders()) == 1


def test_other_reactions_do_nothing(store, order):
    assert approve(store, "C1", MESSAGE, "thumbsup", "U2") is None
    assert store.supplier_orders() == []


def test_reaction_on_another_message_does_nothing(store, order):
    assert approve(store, "C1", OTHER_MESSAGE, APPROVAL_REACTION, "U2") is None
    assert approve(store, "C2", MESSAGE, APPROVAL_REACTION, "U2") is None
    assert store.supplier_orders() == []


def test_each_order_is_approved_separately(store, order):
    other = store.add_order("C1", "U1", "10 sockets")
    store.record_message(other.id, OTHER_MESSAGE)
    assert approve(store, "C1", MESSAGE, APPROVAL_REACTION, "U2")
    assert approve(store, "C1", OTHER_MESSAGE, APPROVAL_REACTION, "U2")
    assert [order_id for order_id, _ in store.supplier_orders()] == [order.id, other.id]
