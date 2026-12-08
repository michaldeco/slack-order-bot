import pytest

from order_bot.tasks import NewOrder, Reaction, order_task, reaction_task
from tests.fakes import MESSAGE


def command(text):
    return {"command": "/order", "text": text, "channel_id": "C1", "user_id": "U1"}


def test_order_job_takes_the_text_after_the_command():
    assert order_task(command("  20 m cable 3x2.5 ")) == NewOrder("C1", "U1", "20 m cable 3x2.5")


@pytest.mark.parametrize("text", ["", "   "])
def test_an_empty_order_is_no_job(text):
    assert order_task(command(text)) is None


def reaction_event(item):
    return {"type": "reaction_added", "user": "U2", "reaction": "white_check_mark", "item": item}


def test_a_reaction_on_a_message_is_a_job():
    item = {"type": "message", "channel": "C1", "ts": MESSAGE}
    assert reaction_task(reaction_event(item)) == Reaction("C1", MESSAGE, "white_check_mark", "U2")


@pytest.mark.parametrize("item_type", ["file", "file_comment"])
def test_a_reaction_on_a_file_is_no_job(item_type):
    item = {"type": item_type, "file": "F1"}  # files have no channel or ts
    assert reaction_task(reaction_event(item)) is None
