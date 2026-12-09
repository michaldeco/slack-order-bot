import logging
import queue
import sqlite3

import pytest

from order_bot.approval import APPROVAL_REACTION
from order_bot.tasks import CatchUp, NewOrder, Reaction
from order_bot.worker import Worker, handle
from tests.fakes import FakeSlack


@pytest.fixture
def slack():
    return FakeSlack()


@pytest.fixture
def worker(tmp_path, slack):
    """A started worker on a database file; each test stops it to finish its tasks."""
    worker = Worker(tmp_path / "bot.sqlite3", slack)
    worker.start()
    return worker


def place(store, slack):
    """Order something; the ts of the bot's message showing the order."""
    handle(store, slack, NewOrder("C1", "U1", "20 m cable"))
    return slack.posts[-1].ts


def test_a_new_order_is_posted_for_approval(store, slack):
    ts = place(store, slack)
    [post] = slack.posts
    assert post.channel == "C1" and post.thread_ts is None
    assert "20 m cable" in post.text and "<@U1>" in post.text and "✅" in post.text
    assert store.order_by_message("C1", ts) is not None


def test_approval_is_confirmed_in_the_order_thread(store, slack):
    ts = place(store, slack)
    handle(store, slack, Reaction("C1", ts, APPROVAL_REACTION, "U2"))
    reply = slack.posts[-1]
    assert reply.thread_ts == ts and "sent to the supplier" in reply.text
    assert len(store.supplier_orders()) == 1


def test_a_reaction_that_approves_nothing_posts_nothing(store, slack):
    ts = place(store, slack)
    handle(store, slack, Reaction("C1", ts, "thumbsup", "U2"))
    assert len(slack.posts) == 1


def test_the_worker_does_queued_jobs_in_order(worker, slack):
    worker.submit(NewOrder("C1", "U1", "cable"))
    worker.submit(Reaction("C1", FakeSlack.ts(1), APPROVAL_REACTION, "U2"))
    worker.stop()
    assert [post.thread_ts for post in slack.posts] == [None, FakeSlack.ts(1)]


def test_a_failed_job_does_not_stop_the_worker(worker, slack, caplog):
    slack.failures = 1
    worker.submit(NewOrder("C1", "U1", "cable"))  # posting fails
    worker.submit(NewOrder("C1", "U1", "sockets"))
    worker.stop()
    [post] = slack.posts
    assert "sockets" in post.text
    assert "task failed" in caplog.text


def test_a_database_that_cannot_be_opened_stops_the_start(tmp_path, slack):
    worker = Worker(tmp_path / "missing folder" / "bot.sqlite3", slack)
    with pytest.raises(sqlite3.OperationalError):
        worker.start()
    worker.thread.join(timeout=1)  # it reports the error, then returns
    assert not worker.thread.is_alive()


def test_a_job_after_stop_is_refused(worker):
    worker.stop()
    with pytest.raises(queue.ShutDown):
        worker.submit(NewOrder("C1", "U1", "cable"))


def test_a_new_order_is_logged_when_placed_and_posted(store, slack, caplog):
    caplog.set_level(logging.INFO, logger="order_bot")
    ts = place(store, slack)
    assert "order #1 placed by U1 in C1: '20 m cable'" in caplog.text
    assert f"order #1 posted as message {ts}" in caplog.text


def test_a_check_added_while_down_is_approved_by_the_catch_up(store, slack):
    ts = place(store, slack)
    slack.reactions_on[ts] = {APPROVAL_REACTION: ["U2"], "eyes": ["U3"]}
    handle(store, slack, CatchUp())
    assert len(store.supplier_orders()) == 1
    reply = slack.posts[-1]
    assert reply.thread_ts == ts and "<@U2>" in reply.text


def test_two_checks_found_by_the_catch_up_send_once(store, slack):
    ts = place(store, slack)
    slack.reactions_on[ts] = {APPROVAL_REACTION: ["U2", "U3"]}
    handle(store, slack, CatchUp())
    assert len(store.supplier_orders()) == 1
    assert len(slack.posts) == 2  # the order and one confirmation


def test_the_catch_up_ignores_other_emoji_and_submitted_orders(store, slack):
    waiting = place(store, slack)
    sent = place(store, slack)
    handle(store, slack, Reaction("C1", sent, APPROVAL_REACTION, "U2"))
    slack.reactions_on = {waiting: {"eyes": ["U3"]}, sent: {APPROVAL_REACTION: ["U2"]}}
    posts = len(slack.posts)
    handle(store, slack, CatchUp())
    assert len(store.supplier_orders()) == 1 and len(slack.posts) == posts


def test_an_unreadable_message_does_not_stop_the_catch_up(store, slack, caplog):
    deleted = place(store, slack)
    ts = place(store, slack)
    slack.unreadable.add(deleted)
    slack.reactions_on[ts] = {APPROVAL_REACTION: ["U2"]}
    handle(store, slack, CatchUp())
    assert [order_id for order_id, _ in store.supplier_orders()] == [2]
    assert "order #1 could not be checked: message_not_found" in caplog.text


def test_an_order_never_posted_is_reported_by_the_catch_up(store, slack, caplog):
    slack.failures = 1
    with pytest.raises(ConnectionError):
        place(store, slack)
    handle(store, slack, CatchUp())
    assert "order #1 was never posted" in caplog.text


def test_the_catch_up_logs_what_it_found(store, slack, caplog):
    place(store, slack)
    with caplog.at_level(logging.DEBUG, logger="order_bot"):
        handle(store, slack, CatchUp())
    assert "order #1 has ✅ from nobody" in caplog.text


def test_a_failed_confirmation_in_the_catch_up_says_the_order_was_sent(store, slack, caplog):
    ts = place(store, slack)
    slack.reactions_on[ts] = {APPROVAL_REACTION: ["U2"]}
    slack.failures = 1  # the confirmation post fails
    handle(store, slack, CatchUp())
    assert len(store.supplier_orders()) == 1
    assert "order #1 was sent, but its confirmation failed" in caplog.text


def test_a_failed_live_confirmation_says_the_order_was_sent(store, slack, caplog):
    ts = place(store, slack)
    slack.failures = 1  # the confirmation post fails
    with pytest.raises(ConnectionError):
        handle(store, slack, Reaction("C1", ts, APPROVAL_REACTION, "U2"))
    assert len(store.supplier_orders()) == 1
    assert "order #1 was sent, but its confirmation failed" in caplog.text
