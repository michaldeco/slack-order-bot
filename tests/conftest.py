import pytest

from order_bot.store import Store


@pytest.fixture
def store():
    """A fresh database in memory for each test."""
    return Store()
