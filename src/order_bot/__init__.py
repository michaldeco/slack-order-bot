"""A small Slack bot for supply orders, built to survive what real bots meet.

A technician orders in a job channel, a ✅ reaction approves the order, and
the bot submits it to the supplier exactly once: whether Slack sends an
event twice, someone reacts twice, or the bot restarts in between. See
docs/PLAN.md.
"""
