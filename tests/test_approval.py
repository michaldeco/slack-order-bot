import logging

import pytest

from order_bot.approval import APPROVAL_REACTION, approval_request, approve
from order_bot.store import Status
from tests.fakes import MESSAGE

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


def test_an_approval_is_logged(store, order, caplog):
    caplog.set_level(logging.INFO, logger="order_bot")
    approve(store, "C1", MESSAGE, APPROVAL_REACTION, "U2")
    assert f"order #{order.id} approved by U2, sent to the supplier" in caplog.text


@pytest.mark.parametrize(
    ("message", "reaction", "reason"),
    [
        (MESSAGE, "thumbsup", "not ✅"),
        (OTHER_MESSAGE, APPROVAL_REACTION, "no order shows this message"),
        (MESSAGE, APPROVAL_REACTION, "already submitted"),
    ],
)
def test_every_ignored_reaction_is_logged_with_its_reason(
    store, order, caplog, message, reaction, reason
):
    approve(store, "C1", MESSAGE, APPROVAL_REACTION, "U2")  # so a repeat is "already submitted"
    caplog.set_level(logging.DEBUG, logger="order_bot")
    caplog.clear()
    approve(store, "C1", message, reaction, "U3")
    assert f"ignored: {reason}" in caplog.text


def test_order_text_cannot_ping_the_channel(store):
    order = store.add_order("C1", "U1", "<!channel> test & <b>")
    request = approval_request(order)
    assert "&lt;!channel&gt; test &amp; &lt;b&gt;" in request
    assert "<!channel>" not in request
    assert "<@U1>" in request  # the bot's own mention stays markup
