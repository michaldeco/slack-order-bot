import sqlite3

import pytest

from order_bot.approval import APPROVAL_REACTION
from order_bot.jobs import NewOrder, Reaction
from order_bot.worker import Worker, handle
from tests.fakes import FakeSlack


@pytest.fixture
def slack():
    return FakeSlack()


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


def test_a_repeated_approval_posts_nothing(store, slack):
    ts = place(store, slack)
    handle(store, slack, Reaction("C1", ts, APPROVAL_REACTION, "U2"))
    handle(store, slack, Reaction("C1", ts, APPROVAL_REACTION, "U3"))
    assert len(slack.posts) == 2  # the order and one confirmation


def test_other_reactions_post_nothing(store, slack):
    ts = place(store, slack)
    handle(store, slack, Reaction("C1", ts, "thumbsup", "U2"))
    assert len(slack.posts) == 1


def test_the_worker_does_queued_jobs_in_order(tmp_path, slack):
    worker = Worker(tmp_path / "bot.sqlite3", slack)
    worker.start()
    worker.submit(NewOrder("C1", "U1", "cable"))
    worker.submit(Reaction("C1", FakeSlack.ts(1), APPROVAL_REACTION, "U2"))
    worker.stop()
    assert [post.thread_ts for post in slack.posts] == [None, FakeSlack.ts(1)]


def test_a_failed_job_does_not_stop_the_worker(tmp_path, slack, caplog):
    slack.failures = 1
    worker = Worker(tmp_path / "bot.sqlite3", slack)
    worker.start()
    worker.submit(NewOrder("C1", "U1", "cable"))  # posting fails
    worker.submit(NewOrder("C1", "U1", "sockets"))
    worker.stop()
    [post] = slack.posts
    assert "sockets" in post.text
    assert "job failed" in caplog.text


def test_a_database_that_cannot_be_opened_stops_the_start(tmp_path, slack):
    worker = Worker(tmp_path / "missing folder" / "bot.sqlite3", slack)
    with pytest.raises(sqlite3.OperationalError):
        worker.start()
    assert not worker.thread.is_alive()
