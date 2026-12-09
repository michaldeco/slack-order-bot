import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from order_bot.store import Status, Store


def test_new_order_is_pending_without_a_message(store):
    order = store.add_order("C1", "U1", "20 m cable 3x2.5")
    assert order.status is Status.PENDING
    assert order.message_ts is None
    assert store.order(order.id) == order


def test_order_ids_increase(store):
    first = store.add_order("C1", "U1", "cable")
    second = store.add_order("C1", "U1", "sockets")
    assert second.id > first.id


def test_unknown_order_raises(store):
    with pytest.raises(KeyError):
        store.order(99)


def test_order_found_by_its_message(store):
    order = store.add_order("C1", "U1", "cable")
    store.record_message(order.id, "1765190000.000100")
    assert store.order_by_message("C1", "1765190000.000100") == store.order(order.id)
    assert store.order_by_message("C2", "1765190000.000100") is None


def test_recording_the_message_of_an_unknown_order_raises(store):
    with pytest.raises(KeyError):
        store.record_message(99, "1765190000.000100")


def test_submitting_an_unknown_order_sends_nothing(store):
    assert not store.submit_once(99)
    assert store.supplier_orders() == []


def test_submit_once_sends_one_supplier_order(store):
    order = store.add_order("C1", "U1", "cable")
    assert store.submit_once(order.id)
    assert not store.submit_once(order.id)
    assert store.supplier_orders() == [(order.id, "cable")]
    assert store.order(order.id).status is Status.SUBMITTED


def test_supplier_orders_are_listed_in_arrival_order(store):
    first = store.add_order("C1", "U1", "cable")
    second = store.add_order("C1", "U1", "sockets")
    store.submit_once(second.id)
    store.submit_once(first.id)
    assert store.supplier_orders() == [(second.id, "sockets"), (first.id, "cable")]


def test_a_failed_send_leaves_the_order_pending(store):
    """Claiming and sending commit together: if sending fails, so does the claim."""
    order = store.add_order("C1", "U1", "cable")
    store.db.execute("DROP TABLE supplier_orders")  # sending will fail
    with pytest.raises(sqlite3.OperationalError):
        store.submit_once(order.id)
    assert store.order(order.id).status is Status.PENDING


def test_submission_survives_a_restart(tmp_path):
    path = tmp_path / "bot.sqlite3"
    order = Store(path).add_order("C1", "U1", "cable")
    assert Store(path).submit_once(order.id)
    restarted = Store(path)
    assert not restarted.submit_once(order.id)
    assert restarted.supplier_orders() == [(order.id, "cable")]


def test_simultaneous_submissions_send_once(tmp_path):
    """Ten workers, each with its own connection, submit the same order at once."""
    path = tmp_path / "bot.sqlite3"
    order = Store(path).add_order("C1", "U1", "cable")
    workers = 10
    start = threading.Barrier(workers)

    def submit(_):
        store = Store(path)
        start.wait()  # all connections open: now they race
        return store.submit_once(order.id)

    # map re-raises a worker's exception here, instead of losing it.
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(submit, range(workers)))

    assert sorted(results) == [False] * (workers - 1) + [True]
    assert Store(path).supplier_orders() == [(order.id, "cable")]


def test_pending_orders_oldest_first_without_submitted_ones(store):
    first = store.add_order("C1", "U1", "cable")
    sent = store.add_order("C1", "U1", "sockets")
    third = store.add_order("C1", "U1", "breakers")
    store.submit_once(sent.id)
    assert [order.id for order in store.pending_orders()] == [first.id, third.id]
