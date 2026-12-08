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
   reactions only in channels it is a member of.
6. **Run it:** `make run`. The log shows "Bolt app is running!" when it
   is connected; Ctrl+C stops it after finishing queued work. Orders are
   kept in `order-bot.sqlite3` (or the file named by `ORDER_BOT_DB`).

**What to try**

- `/order 20 m cable 3x2.5`: the bot posts the order. React with ✅: a
  confirmation appears in the order's thread.
- React again, or remove the ✅ and add it back: nothing more happens (the
  order was sent once).
- React with another emoji, or ✅ on any other message: nothing happens.
- `/order` with no text: a hint only you can see.
- `/order <!channel> test & <b>`: how Slack passes special characters
  through (see "User text in the bot's messages" in docs/PLAN.md).
