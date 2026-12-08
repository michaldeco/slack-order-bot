# Slack order bot

A small Slack bot for supply orders. A technician orders in a job channel,
a ✅ reaction approves the order, and the bot submits it to the supplier
**exactly once**: whether Slack sends an event twice, someone reacts twice,
or the bot restarts in between. After downtime it catches up on what was
approved meanwhile, without bursting into Slack's rate limits.

Built to learn, and to show, what keeps a business's Slack bot reliable:
idempotent actions, ordering, catch-up after outages, running always on.
The supplier is a fake (a local table); everything else is real Slack.

Work in progress: see [docs/PLAN.md](docs/PLAN.md).

```sh
make validate   # lint, format check, type check, tests
make format     # fix formatting
make            # list all commands
```
