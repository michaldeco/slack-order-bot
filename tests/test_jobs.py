import pytest

from order_bot.jobs import NewOrder, Reaction, order_job, reaction_job


def command(text):
    return {"command": "/order", "text": text, "channel_id": "C1", "user_id": "U1"}


def test_order_job_takes_the_text_after_the_command():
    assert order_job(command("  20 m cable 3x2.5 ")) == NewOrder("C1", "U1", "20 m cable 3x2.5")


@pytest.mark.parametrize("text", ["", "   "])
def test_an_empty_order_is_no_job(text):
    assert order_job(command(text)) is None


def reaction_event(item_type):
    item = {"type": item_type, "channel": "C1", "ts": "1765190000.000100"}
    if item_type != "message":
        item = {"type": item_type, "file": "F1"}  # files have no channel or ts
    return {"type": "reaction_added", "user": "U2", "reaction": "white_check_mark", "item": item}


def test_a_reaction_on_a_message_is_a_job():
    assert reaction_job(reaction_event("message")) == Reaction(
        "C1", "1765190000.000100", "white_check_mark", "U2"
    )


@pytest.mark.parametrize("item_type", ["file", "file_comment"])
def test_a_reaction_on_a_file_is_no_job(item_type):
    assert reaction_job(reaction_event(item_type)) is None
