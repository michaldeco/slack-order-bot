import logging
import queue
from typing import cast

import pytest
from slack_bolt import App, BoltRequest
from slack_bolt.authorization import AuthorizeResult
from slack_sdk import WebClient

from order_bot.slack_app import RESTARTING, USAGE, SlackPoster, register, required_env
from order_bot.tasks import NewOrder, Reaction
from tests.fakes import MESSAGE, FakeSlack


def fake_authorize(**kwargs):
    """Signed in without asking Slack (real apps check the token with Slack's API)."""
    return AuthorizeResult(
        enterprise_id=None, team_id="T1", bot_token="xoxb-test", bot_user_id="UBOT", bot_id="B1"
    )


@pytest.fixture
def queued():
    return []


def make_app(submit):
    # process_before_response: run handlers before answering, so tests
    # needn't wait for bolt's background thread.
    app = App(
        authorize=fake_authorize, request_verification_enabled=False, process_before_response=True
    )
    register(app, submit)
    return app


@pytest.fixture
def app(queued):
    return make_app(queued.append)


def closed_queue(task):
    raise queue.ShutDown


def send(app, body, headers=None):
    return app.dispatch(BoltRequest(body=body, mode="socket_mode", headers=headers))


def order_command(text):
    return {"command": "/order", "text": text, "channel_id": "C1", "user_id": "U1", "team_id": "T1"}


def reaction(item):
    event = {"type": "reaction_added", "user": "U2", "reaction": "white_check_mark", "item": item}
    return {"type": "event_callback", "team_id": "T1", "event": event}


def test_an_order_is_queued(app, queued):
    response = send(app, order_command("20 m cable"))
    assert response.status == 200 and response.body == ""
    assert queued == [NewOrder("C1", "U1", "20 m cable")]


def test_an_empty_order_gets_the_usage_and_queues_nothing(app, queued):
    assert send(app, order_command("")).body == USAGE
    assert queued == []


def test_a_reaction_on_a_message_is_queued(app, queued):
    send(app, reaction({"type": "message", "channel": "C1", "ts": MESSAGE}))
    assert queued == [Reaction("C1", MESSAGE, "white_check_mark", "U2")]


def test_a_reaction_on_a_file_queues_nothing(app, queued):
    send(app, reaction({"type": "file", "file": "F1"}))
    assert queued == []


def test_an_order_during_shutdown_is_refused_not_lost():
    assert send(make_app(closed_queue), order_command("20 m cable")).body == RESTARTING


def test_a_reaction_during_shutdown_is_logged(caplog):
    item = {"type": "message", "channel": "C1", "ts": MESSAGE}
    send(make_app(closed_queue), reaction(item))
    assert "left for the catch-up" in caplog.text


def test_a_missing_token_stops_with_a_hint(monkeypatch):
    monkeypatch.delenv("SLACK_APP_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="SLACK_APP_TOKEN is not set"):
        required_env("SLACK_APP_TOKEN")


class FakeClient:
    """Slack's WebClient, as far as SlackPoster uses it."""

    def __init__(self):
        self.calls = []

    def chat_postMessage(self, **kwargs):
        self.calls.append(kwargs)
        return {"ok": True, "channel": kwargs["channel"], "ts": MESSAGE}

    def reactions_get(self, **kwargs):
        self.calls.append(kwargs)
        message = {"type": "message", "text": "Order #1: cable", "ts": kwargs["timestamp"]}
        if kwargs["timestamp"] == MESSAGE:
            message["reactions"] = [
                {"name": "white_check_mark", "users": ["U1", "U2"], "count": 2},
                {"name": "eyes", "users": ["U3"], "count": 1},
            ]
        return {"ok": True, "type": "message", "channel": kwargs["channel"], "message": message}


def test_the_poster_posts_to_a_channel_and_returns_the_ts():
    client = FakeClient()
    ts = SlackPoster(cast(WebClient, client)).post("C1", "Order #1: cable")
    assert ts == MESSAGE
    assert client.calls == [{"channel": "C1", "text": "Order #1: cable", "thread_ts": None}]


def test_the_poster_replies_in_a_thread():
    client = FakeClient()
    SlackPoster(cast(WebClient, client)).post("C1", "sent", thread_ts=MESSAGE)
    assert client.calls[0]["thread_ts"] == MESSAGE


def test_the_poster_reads_who_reacted_with_what():
    client = FakeClient()
    reactions = SlackPoster(cast(WebClient, client)).reactions("C1", MESSAGE)
    assert reactions == {"white_check_mark": ["U1", "U2"], "eyes": ["U3"]}
    assert client.calls == [{"channel": "C1", "timestamp": MESSAGE, "full": True}]


def test_a_message_without_reactions_has_none():
    client = FakeClient()
    assert SlackPoster(cast(WebClient, client)).reactions("C1", FakeSlack.ts(2)) == {}


def test_a_reaction_resent_by_slack_is_logged_as_such(app, queued, caplog):
    item = {"type": "message", "channel": "C1", "ts": MESSAGE}
    with caplog.at_level(logging.DEBUG, logger="order_bot"):
        send(app, reaction(item), headers={"x-slack-retry-num": ["1"]})
    assert "(resent by Slack, retry 1)" in caplog.text
    assert len(queued) == 1  # queued as usual: the claim makes it harmless


def test_a_first_delivery_is_not_logged_as_resent(app, queued, caplog):
    item = {"type": "message", "channel": "C1", "ts": MESSAGE}
    with caplog.at_level(logging.DEBUG, logger="order_bot"):
        send(app, reaction(item), headers={"x-slack-retry-num": ["0"]})
    assert "reaction white_check_mark" in caplog.text and "resent" not in caplog.text
