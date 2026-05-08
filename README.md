# telegram-ops-bot

> **Multi-bot Telegram framework with Supabase-coordinated leasing and automatic
> failover between team laptops.**

Built originally for an internal data-ops team where five engineers each had
their own Telegram bot for ad-hoc DB extracts. The problem: a bot only worked
when its owner's laptop was on. This project fixes that — **any teammate's
laptop can run any teammate's bot**, with automatic owner-preference and
health-based failover, coordinated through a free Supabase project.

No central server. No webhook. Plain long-poll. Drop it on every laptop and
the pool self-organizes.

---

## Why this is interesting

- **Lease-based leader election, no central server.** Each laptop heartbeats
  into Supabase and atomically claims free leases via a unique constraint on
  `bot_id`. The first laptop to insert wins; the rest move on.
- **Owner-preference with health-based failover.** A bot prefers to run on its
  owner's laptop. If that laptop's DB connection is down (or the laptop is
  asleep), another healthy laptop picks it up within ~60 s. When the owner
  recovers, the bot migrates back automatically.
- **Telegram's "one poller per token" rule respected.** With proper leasing,
  exactly one laptop polls each token at any time, so no `409 Conflict` storms.
- **Zero-config laptop identity.** Each laptop generates a stable
  `<hostname>-<random4>` id on first run and keeps it across reboots.
- **Forced overrides for ops debugging.** Pin a bot to a specific laptop with
  one call, useful when a teammate goes on leave.
- **Library, not a framework.** Bring your own command handlers — `botpool`
  only owns the runtime + leasing. Wire commands the same way you would in
  vanilla python-telegram-bot.

---

## Architecture

```
                   ┌──────────────────────┐
                   │   Supabase (3 tables)│
                   │  registry · status · │
                   │       leases         │
                   └──────────┬───────────┘
                              │
        heartbeat / claim / release  (every 20 s, all laptops)
                              │
        ┌─────────────────────┼─────────────────────┐
        │                     │                     │
   ┌────▼────┐          ┌─────▼────┐          ┌─────▼────┐
   │ Laptop A│          │ Laptop B │          │ Laptop C │
   │  ⌁ healthy          ⌁ DB down            ⌁ asleep    
   │ holds:  │          │ holds:   │          │ holds:   │
   │ @AliceB │          │ @CarolB  │          │   ─      │
   │ @BobBot │          │          │          │          │
   └─────────┘          └──────────┘          └──────────┘

   Telegram users message @AliceBot, @BobBot, @CarolBot — long-poll
   delivery routes to whichever laptop currently holds the lease.
```

**Failover scenario:** Laptop A is holding `@AliceBot`. A's network drops →
its heartbeat goes stale → 60 s later B's reconcile reaps A's lease →
B claims `@AliceBot` → users see ~30–60 s of "queued" before a reply, then
business as usual. When A reconnects, A's heartbeat returns; B notices the
rightful owner is healthy again and releases on the next tick.

---

## Quick start

You need Python 3.10+, a Telegram bot token, your own Telegram user id, and a
free Supabase project.

Before using this outside a trusted internal laptop pool, read
[Security Notes](SECURITY.md). The demo Supabase schema is intentionally
permissive so laptops can coordinate without a server.

```bash
# 1. Install
pip install -r requirements.txt

# 2. Schema (one-time): paste sql/schema.sql into Supabase SQL editor

# 3. Configure
cp .env.example .env
$EDITOR .env          # fill in SUPABASE_URL, SUPABASE_ANON_KEY, DEMO_BOT_TOKEN, DEMO_BOT_OWNER_TG_ID

# 4. Register your bot in Supabase  (one row in botpool_registry)
#    Easiest way: paste this into the SQL editor (replace the placeholders):
#
#       insert into botpool_registry (token, owner_name, tg_user_id)
#       values ('123456:ABCDEF', 'You', 123456789);

# 5. Run the demo
python examples/demo_bot.py
```

Open Telegram, message your bot:

```
/start
/whoami
/echo hello pool
/roll 20
/uptime
```

To see failover in action: run `examples/demo_bot.py` on a **second** machine
with the same `.env` and the same bot row. Both will heartbeat, but only one
holds the lease. Stop the holder with Ctrl+C → the other claims the bot
within ~60 s, automatically.

---

## Library API

```python
from botpool import BotPool, BotSpec
from botpool.supabase_client import SupabaseClient

sb = SupabaseClient(url=..., anon_key=...)

def health_probe() -> tuple[bool, str]:
    # Return (True, "info") if your laptop can serve requests, else (False, "why").
    return True, "ok"

pool = BotPool(supabase=sb, health_probe=health_probe, label="alice-laptop")

@pool.handler_setup
async def setup(spec, app):
    # Wire python-telegram-bot handlers per bot here.
    from telegram.ext import CommandHandler

    async def cmd_ping(update, ctx):
        await update.message.reply_text(f"pong from <b>{spec.name}</b>")

    app.add_handler(CommandHandler("ping", cmd_ping))

pool.start()         # runs forever in background threads
# pool.stop()        # graceful shutdown — releases leases
```

### Conversation state

For multi-step commands (e.g. `/cdr` → reply with form → confirm), there's a
small in-memory store:

```python
from botpool import ConversationStore

convs = ConversationStore()
convs.set(chat_id, kind="cdr", stage="await_template",
          data={"foo": "bar"}, ttl_seconds=300)
state = convs.get(chat_id)   # None if expired or never set
```

State is per-laptop, per-process — if a laptop fails over mid-conversation,
the user just resends the form. Deliberately simple.

### Admin overrides

```python
from botpool.lease_manager import force_lease, clear_forced_lease

force_lease(sb, bot_id=42, target_laptop_id="alice-laptop-a3f7", ttl_seconds=600)
# … bot is pinned to that laptop, ignoring owner preference …
clear_forced_lease(sb, bot_id=42)
```

---

## Configuration knobs

| Setting | Default | Where |
|---|---|---|
| Heartbeat interval | 20 s | `BotPool(heartbeat_interval=...)` |
| Lease TTL          | 60 s | `BotPool(lease_ttl=...)` |
| Laptop id          | `<hostname>-<rand4>` (auto, persisted to `~/.botpool/laptop_id.txt`) | `get_laptop_id()` |
| Health probe       | required | `BotPool(health_probe=...)` |

Heartbeat × TTL controls the **failover window**. Defaults give 20–60 s
worst-case failover. Halve them for ~10–30 s, at the cost of more Supabase
chatter. Don't go below ~10 s — clock skew between laptops gets dicey.

---

## What's not here

Honest list of limitations so you know the trade-offs:

- **Long-poll only.** No webhook mode. Adding one is straightforward but the
  whole point of leasing is "no public endpoint required."
- **No per-laptop concurrency cap.** If one laptop holds 5 bots and a heavy
  job runs on each, that laptop will thrash. Easy add, just hasn't been needed
  yet.
- **Single-tenant access control.** Each bot answers only its registered
  `tg_user_id`. No groups, roles, or multi-user rules.
- **No built-in metrics endpoint.** The `botpool_status` table is your
  dashboard.
- **Conversation state is in-memory.** Survives only inside one laptop's
  process. Fine for the typical "fill in this form" pattern; not for
  long-running flows.

---

## Development

```bash
python -m py_compile botpool/*.py examples/*.py
# That's the test suite for now. Honest. Unit tests are a TODO.
```

Contributions welcome. Particularly:

- A real test suite (`pytest` + a stub Supabase client)
- A CLI for admin: `botpool-admin status`, `botpool-admin force <bot> <laptop>`
- Webhook mode + a sample Edge Function for it

---

## Deployment and security

- [Deployment Guide](DEPLOYMENT.md) covers Supabase setup, laptop rollout, and
  failover checks.
- [Security Notes](SECURITY.md) covers `.env` handling, Telegram token
  rotation, and the broad anon policies in the demo schema.

---

## License

MIT — see [LICENSE](LICENSE).

## Author

[Ali Alzein](https://github.com/alialzein)
