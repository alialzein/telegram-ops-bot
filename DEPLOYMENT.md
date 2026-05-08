# Deployment Guide

This guide is for the internal laptop-pool model: multiple trusted laptops run
the same bot pool, and Supabase coordinates which laptop owns each Telegram bot.

## Prerequisites

- Python 3.10 or newer
- A dedicated Supabase project
- Telegram bot tokens created with BotFather
- The Telegram user id for each bot owner

## Supabase Setup

1. Create a dedicated Supabase project for the bot pool.
2. Open the Supabase SQL editor.
3. Paste and run `sql/schema.sql`.
4. Confirm these tables exist:
   - `botpool_registry`
   - `botpool_status`
   - `botpool_leases`

The included schema is intentionally permissive for trusted laptops. Read
`SECURITY.md` before sharing the Supabase anon key with anyone.

## Laptop Setup

Run these steps on each trusted laptop.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env`:

```bash
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_ANON_KEY=replace-me
DEMO_BOT_TOKEN=replace-me
DEMO_BOT_OWNER_TG_ID=replace-me
```

On Windows PowerShell, activate the virtual environment with:

```powershell
.\.venv\Scripts\Activate.ps1
```

## Register Bots

Insert one row per bot in Supabase:

```sql
insert into botpool_registry (token, owner_name, tg_user_id)
values ('replace-with-bot-token', 'Ali', 123456789);
```

Optional: set `owner_laptop` after the owner laptop has generated its id in
`~/.botpool/laptop_id.txt`.

## Run

```bash
python examples/demo_bot.py
```

Start the same command on a second trusted laptop to verify failover. Only one
laptop should hold the lease for a bot at a time.

## Failover Test

1. Start the demo on two laptops.
2. Message the Telegram bot with `/whoami`.
3. Stop the laptop currently holding the lease.
4. Wait up to the lease TTL, normally around 60 seconds.
5. Message `/whoami` again and confirm another laptop replies.

## Operations Checklist

- Use a dedicated Supabase project for the pool.
- Keep `.env` out of git and outside shared folders.
- Do not expose the Supabase anon key to public clients.
- Rotate Telegram tokens when a laptop or `.env` may be compromised.
- Monitor `botpool_status` for stale laptops.
- Clear forced leases after temporary debugging.
- Back up the bot registry if it becomes operationally important.
