import socket

import pytest

from order_bot.store import Store


@pytest.fixture
def store():
    """A fresh database in memory for each test."""
    return Store()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests never talk to Slack: any connection attempt fails the test."""

    def refuse(*args, **kwargs):
        raise RuntimeError("a test tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
