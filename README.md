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

## Trying it in Slack

You need a Slack workspace where you may install apps; a free one works
(create it at slack.com). About 15 minutes the first time.

1. **Create the app.** At https://api.slack.com/apps: *Create New App* →
   *From a manifest* → pick your workspace → paste
   [docs/slack-app-manifest.yaml](docs/slack-app-manifest.yaml) → *Create*.
2. **App token** (lets the bot connect in Socket Mode). *Basic
   Information* → *App-Level Tokens* → *Generate Token and Scopes*: any
   name, scope `connections:write` → *Generate*. Copy the `xapp-...` token.
3. **Bot token.** *Install App* → *Install to Workspace* → *Allow*. Copy
   the *Bot User OAuth Token* (`xoxb-...`).
4. **Tokens into `.env`** (never committed): `cp .env.example .env`, then
   paste both tokens.
5. **A channel for a job.** In Slack, create a channel (e.g.
   `#job-test`) and invite the bot: `/invite @Order Bot`. The bot sees
   reactions and can post only in channels it is a member of: `/order`
   elsewhere is saved but can't be posted, and for now only the log says
   so (`not_in_channel`; handled in PR 3, docs/PLAN.md).
6. **Run it:** `make run`. The log shows "Bolt app is running!" when it
   is connected, then one line per order placed, posted and approved.
   `make run LOG_LEVEL=DEBUG` also shows every event received and why
   one was ignored (e.g. "✅ on order #1 ignored: already submitted"). Orders are kept in `order-bot.sqlite3` (or the file
   named by `ORDER_BOT_DB`).

**Stopping it.** Ctrl+C (or SIGTERM, as sent by systemd or `kill`)
closes the Slack connection, then finishes the tasks already queued; a
second Ctrl+C is ignored meanwhile. An `/order` arriving during those
milliseconds is answered "restarting, try again". Anything that happens
while the bot is not running is missed for now: Slack shows an error for
`/order`, and a ✅ waits on its message until the catch-up (PR 3) checks
pending orders at startup.

**What to try**

- `/order 20 m cable 3x2.5`: the bot posts the order. React with ✅: a
  confirmation appears in the order's thread.
- React again, or remove the ✅ and add it back: nothing more happens (the
  order was sent once).
- React with another emoji, or ✅ on any other message: nothing happens.
- `/order` with no text: a hint only you can see.
- `/order <!channel> test & <b>`: the order is shown exactly as typed,
  and nobody is notified (see "User text in the bot's messages" in
  docs/PLAN.md).
- Catch-up: `/order` something, stop the bot (Ctrl+C), react with ✅, and
  start it again: the confirmation appears within seconds of the start
  (the log shows "catch-up: checking 1 pending order(s)").
