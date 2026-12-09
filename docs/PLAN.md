# Plan: a supply-order Slack bot that survives real conditions

**Why this bot:** an Upwork posting (2026-12-05, a 7-person US electrical
contractor) describes about 11 small Python services behind a Slack bot:
job closeouts, photo checks, supply-house orders, lookups in their
field-service software. The services poll Slack from a hosted machine that
sleeps when idle, which causes stale records, delayed orders, missed photos
and rate-limit bursts after each wake-up. They want an audit, a review of
the move to an always-on server, and part-time oversight. This bot copies
the riskiest part of such a system at a tiny scale: supply orders, where a
bug costs real money.

## What it does

1. A technician orders in a job channel: `/order 20 m cable 3x2.5`.
2. The bot posts the order and asks for approval.
3. A ✅ reaction on the order message approves it.
4. The bot submits it to the supplier (a fake: a local table) **exactly
   once** and confirms in the thread: "Order #17 sent to the supplier."
5. It stays correct when things go wrong: a reaction added twice, an event
   Slack sends again, the bot stopped and restarted with approvals waiting.

## How it is tested

| Layer | How | What it proves |
|---|---|---|
| Automated tests (pytest, no Slack) | The logic is separate from Slack; tests feed it events: the same approval twice, a resent event, a restart with approvals waiting | Exactly-once orders, catch-up, ordering; repeatable in seconds |
| Real Slack (by hand) | A free Slack workspace; the bot runs locally in Socket Mode (no server, no public address) | It really works: approve, stop the bot, approve again, restart, watch it catch up |

## Pull requests

About 200 changed code lines each (src and tests; docs, docstrings and
comments don't count: `make loc`).

| PR | What | Code lines (src + tests) | Status |
|---|---|---|---|
| 0. Skeleton | uv project, Makefile (test, lint, format, types, `loc`), README, `.env` example, this plan | ~20 (mostly config, not counted) | done |
| 1. Orders and exactly-once | Order and its states, SQLite store, approve → submit once to a fake supplier; tests for a resent event, two approvers, a restart, ten simultaneous approvals, a failed send. Exercise: the atomic claim | ~100 + ~100 (210) | done (#1) |
| 2a. Tasks and the worker | Slack payloads → plain tasks (`/order`, `reaction_added`); one worker thread owns the database and handles tasks in arrival order; Slack behind a one-method interface (a fake in tests); a failed task is logged, the worker goes on; tests can't reach the network. Exercise: `reaction_task` | ~110 + ~60 (200) | done (#3) |
| 2b. Slack wiring | `slack_bolt` in Socket Mode: handlers acknowledge and queue; the real poster (`chat_postMessage`); `make run`; a clean shutdown (stop taking events, finish queued tasks); the Slack app manifest and setup steps (README). Exercise: `SlackPoster.post`; tests dispatch fake payloads through bolt; check in real Slack how `/order` text arrives (escaped or not) before posting it back | ~75 + ~125 (200) | done (#4) |
| 3a. Catch-up after a restart | The first task on every start: for each pending order, ask Slack who reacted (`reactions.get`), and send each ✅ found through the normal approval (the claim keeps it exactly-once); one call per pending order, not a re-read of channels; Slack's 429 "slow down" retried after Retry-After (slack_sdk's `RateLimitErrorRetryHandler`). Exercise: `SlackPoster.reactions`. Review fixes: honest logs, no `channels:history` | ~80 + ~100 (180) | done (#5) |
| 3b. Failed posts | Retry failed Slack posts with back-off and repair what retries can't (see "Slack posts can fail" below): orders never posted (the catch-up already reports them), confirmations never posted. Temporary errors retried with back-off; permanent ones (`not_in_channel`, `channel_not_found`, `is_archived`) and orders still failing after 1 hour (user, 2026-12-09): status `failed` and a DM to the requester; a rare duplicate post after a lost response accepted, no `channels:history`. Exercise: deciding whether a Slack error is temporary or permanent | ~100 + ~80 | planned |
| 3c. The timer | A periodic catch-up (from the review of #5), so an order skipped on a rate limit, or a failed post, is retried within minutes, not at the next restart. Orders nobody approves expire after `ORDER_EXPIRY_DAYS` days (user, 2026-12-09; default 7): status `expired`, a note in the order's thread, left out of the catch-up, so the pending list stays small | ~60 + ~60 | planned |
| 3d. Grace period and cancel | See "Order lifecycle" below. ✅ sets `approved` and `send_at`; the timer sends when it is due (`ORDER_SEND_DELAY_MINUTES`, default 5, 0 = at once); ❌ cancels a pending or approved order, by the requester, an approver of that order, or an admin (`ORDER_ADMINS`). Exercise: the catch-up's rule when it finds both ✅ and ❌ | ~80 + ~80 | planned |
| 3e. Re-check at send time, urgent | Just before sending, re-read the message's reactions: ✅ removed meanwhile undoes the approval (also if removed during downtime), ❌ cancels; 🚨 + ✅ skips the wait | ~50 + ~60 | planned |
| 4. Always on | systemd unit, a heartbeat or health log line, README "operating it" | ~40 + ~20 | planned |

Total about 1,400 code lines (first estimate 700–800, before 3b–3e were added on 2026-12-09). A proposal for the
posting can go out after PR 2b (a working bot) or PR 3 (catch-up, the
posting's main pain point).

## Observations (2026-12-08)

- **Approval by reaction, not by button.** Slack has two kinds of input:
  messages and reactions, which stay in the channel history and can be read
  back later; and interactions (button clicks, menus), which exist only as
  a live event. A click while the bot is down is lost: Slack shows the user
  an error and never sends it again. A bot that must catch up after
  downtime has to take its decisions from the history, so approval is a ✅
  reaction. Probably why the posting mentions "picking up orders approved
  in Slack DMs": a problem they have met.
- **Exactly once is a property of the order, not of the event.** Slack
  sends an event again if the bot doesn't acknowledge it within 3 seconds,
  and a bot catching up after downtime may see an approval it already
  handled; deduplicating event IDs catches those. But two people adding ✅
  to the same order are two different events, so the guarantee sits on the
  order: "submit only if still pending", checked and changed in one SQL
  statement. Doing it twice then has the same effect as once (idempotent),
  and event IDs add nothing (dropped 2026-12-08). For an electrician, a
  double order is real money and a confused supplier.
- **Check and change in one step.** "Read the status, then update" lets two
  workers both read "pending" and both submit; a test with ten simultaneous
  approvals catches it (checked 2026-12-08: the naive version fails).
  `UPDATE ... WHERE status = 'pending'` and "did a row change?" is atomic.
- **A real supplier can't join our transaction.** Here the fake supplier is
  a table in the same SQLite file, so claiming and sending commit together.
  With a supplier's API, a crash between "claimed" and "sent" leaves an
  order claimed but never sent, or sent but not recorded. The usual answer:
  record the intent first (an outbox), send with an idempotency key (the
  order id) that the supplier deduplicates, and retry until confirmed.
  Worth asking about in an audit: does their supply-house API accept one?
- **Keep Slack out of the logic.** The core takes plain events ("order
  17 approved by U2") and returns actions ("submit order 17", "reply
  this"); a thin layer translates to and from Slack. That makes the core
  testable without Slack, and it is an audit point in itself: logic
  tangled with Slack calls can only be tested by clicking.
- **Polling vs events.** The client's services poll Slack; the Events API
  or Socket Mode pushes events instead, so nothing is polled while idle and
  nothing bursts on wake-up. Catch-up still re-reads state once after
  downtime (each pending order's reactions), paced to Slack's rate limits.
- **Threads: one worker owns the database (for PR 2, 2026-12-08).**
  slack_bolt runs event handlers on a thread pool, and an SQLite
  connection may only be used by the thread that opened it. Plan: each
  handler only acknowledges the event (within Slack's 3 seconds) and puts
  it on a queue; one worker thread takes events off the queue in order and
  is the only one using the Store. That also gives the ordering the posting
  asks for ("per-conversation ordering") and keeps slow supplier calls out
  of the 3-second window. Events still in the queue when the bot dies are
  recovered by the catch-up (PR 3a), which re-checks pending orders.
- **Slack posts can fail after a database change (review of #3,
  2026-12-08).** A task that changes the database and then posts to Slack
  is two steps that can't share a transaction, like the real supplier
  above. Three cases, all left for PR 3:
  1. An order is sent to the supplier, but the confirmation post fails:
     nobody hears it was sent, and a second ✅ does nothing (the order is
     already submitted). People may order by hand again.
  2. A new order is saved, but posting it fails: the requester hears
     nothing, and the order stays pending with no message to approve.
     Reachable in real Slack today: `/order` in a channel the bot isn't a
     member of fails with `not_in_channel` (review of #4).
  3. The order is posted, but saving its message id fails: people see
     "React with ✅", and their ✅ is ignored.
  The usual answer: retry posts with back-off until Slack confirms
  (Retry-After on rate limits), record which posts are done, and let the
  catch-up repair the rest (re-post a missing confirmation). Re-linking an
  order to its message from the channel history was decided against
  (2026-12-09): it needs `channels:history`; a rare duplicate post is
  accepted instead.
- **A dead thread in a live process (review of #3, 2026-12-08).** If the
  worker thread dies, the process keeps running: Slack still gets its
  acknowledgements, and nothing is done. systemd's restart-on-failure
  doesn't help, because the process hasn't failed. So the worker opens
  the database at startup (a bad path stops the bot loudly), survives
  failed tasks, and PR 4's heartbeat must come from the worker thread
  itself, not from the process.
- **User text in the bot's messages (review of #3; tested in real Slack
  2026-12-08).** Slack delivers `/order` text exactly as typed
  (`should_escape: false`), and the bot posted it back unchanged: an order
  "<!channel> test" rendered as a real @channel mention and notified the
  whole channel from the bot's account. Fixed in #4: `slack_escaped`
  escapes &, < and > in user text where it enters the message; the stored
  order keeps the text as typed, and the bot's own `<@U...>` mention stays
  markup.
- **Commands leave no trace; reactions do (review of #4, 2026-12-08).**
  Slack never stores a slash command: an `/order` the bot acknowledged and
  then lost is gone for good, so the bot queues it first and acknowledges
  after (during shutdown it answers "restarting, try again"). A ✅ is
  state on the message: one missed during shutdown or downtime can be
  found later. The catch-up (PR 3) therefore re-checks pending orders
  rather than reading whole channels: for each order still pending, ask
  Slack who reacted to its message (`reactions.get`). Reading history
  would be needed only to re-link an order whose message id wasn't saved;
  not worth the `channels:history` permission (least privilege): removed
  from the manifest in PR 3a (2026-12-09).
- **Slack resends missed events, for a few minutes (seen in real Slack,
  2026-12-09).** A ✅ added while the bot was down arrived as a live event
  about a minute after the restart, after the catch-up had already sent the
  order; the claim ignored it ("already submitted"). Slack retries an event
  it couldn't deliver a few times over a few minutes, then drops it: a
  short outage gives duplicates, a long one loses events. Both need the
  same design: deduplicate on the order, and re-read state after a restart.
  The bot logs Slack's retry counter at DEBUG.
- **Order lifecycle (user's ideas, 2026-12-09).** Between ✅ and the
  supplier there were only seconds: no time to cancel. So a grace period,
  like an e-mail's "undo send":

  ```
  pending ──✅──▶ approved ──(send_at passed)──▶ submitted
     │               │
     └──❌──▶ cancelled ◀──❌──┘
  ```

  - ✅ sets `approved` and stores `send_at = now + ORDER_SEND_DELAY_MINUTES`
    (env var, default 5; 0 sends at once) in the database, not in a timer
    in memory: a restart can't lose or mis-time it. The thread says "goes
    to the supplier at 14:05 unless someone reacts ❌" (Slack's
    `<!date^…>` shows each reader's local time).
  - The timer sends due orders with the same atomic claim (approved →
    submitted). Every transition out of a state is one conditional
    UPDATE, so a ✅ and an ❌ at the same moment can't both win.
  - Decide from the reactions on the message at send time, not from
    events: re-read them just before sending. ✅ gone → back to pending
    ("approval withdrawn"); ❌ present → cancelled. This also covers a ✅
    removed while the bot was down; `reaction_removed` events, if
    subscribed at all, only give instant feedback in the thread.
  - Who may cancel (user): the requester, anyone who approved that
    order, and admins listed in `ORDER_ADMINS` (env var, comma-separated
    Slack user ids). Note: today anyone in the channel may approve;
    restricting approval (e.g. `ORDER_APPROVERS`) is a separate decision.
  - Urgent: 🚨 (`rotating_light`) doesn't approve on its own (or one
    emoji would bypass approval); 🚨 + ✅, in either order, sends at once.
    ❌ beats 🚨. After downtime, the catch-up handles urgent orders
    first.
  - Ambiguous after downtime (✅ and ❌ both present, order unknown, since
    Slack doesn't say when each was added): cancel wins and the thread
    says so. Not ordering is the safer failure; a person can re-order.
  - A submitted order can't be cancelled by the bot: it replies "already
    sent, please contact the supplier" (with a real supplier API, its
    cancel call would go here).
  - Every new setting goes into .env.example with a comment saying what
    it sets and its default (user, 2026-12-09).
- **Shutdown (review of #4).** systemd, `kill` and `docker stop` send
  SIGTERM, not Ctrl+C: both run the same clean shutdown (stop taking
  events, finish queued tasks). A second signal is ignored while
  finishing, since cutting a task in half can leave an order posted but
  not approvable.
