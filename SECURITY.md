# Security Notes

This project coordinates Telegram bot leases through Supabase. It is designed
for a trusted internal laptop pool, not for public clients.

## Secrets

- Keep real values in `.env` only. The file is ignored by git.
- Never commit Telegram bot tokens, Supabase keys, laptop ids, logs, or local
  database files.
- Rotate a Telegram bot token in BotFather if it appears in git history,
  screenshots, chat, logs, or an exposed Supabase table.
- Rotate the Supabase anon key or move to a fresh Supabase project if the anon
  key was shared outside the trusted team.

## Supabase Access

`sql/schema.sql` intentionally grants broad anon read/write access to the
registry, status, and leases tables. This keeps the no-server laptop model
simple, but it has an important trade-off: anyone with the anon key can read
rows in `botpool_registry`, including Telegram bot tokens.

Use the included schema only when all of these are true:

- The Supabase project is dedicated to this bot pool.
- The anon key is stored only in trusted laptops' `.env` files.
- The key is not embedded in a website, public mobile app, public desktop app,
  or shared support script.
- The bot tokens in `botpool_registry` are considered sensitive operational
  credentials.

For a broader deployment, replace the open anon policies with one of these
patterns:

- A small backend service that uses the Supabase service role key server-side.
- Supabase RPC functions that expose only heartbeat, claim, release, and status
  operations.
- Authenticated users with JWT claims and row-level policies scoped per team.

## Laptop Safety

Each laptop writes a stable id to `~/.botpool/laptop_id.txt`. Protect that file
and the local `.env` because together they identify and authorize the laptop in
the pool.

If a laptop is lost or compromised:

1. Disable or delete its row in `botpool_status`.
2. Clear any forced leases targeting that laptop.
3. Rotate affected Telegram bot tokens.
4. Rotate Supabase credentials if `.env` may have been exposed.

## Logging

Avoid logging full Telegram tokens, Supabase keys, user-submitted sensitive
data, or SQL result payloads that include `botpool_registry.token`.

## Reporting

If you find a vulnerability, open a private issue or contact the repository
owner directly before publishing details.
