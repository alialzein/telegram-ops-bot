"""
demo_bot.py — minimal example of using botpool.

What this shows:
  • One BotPool with one or more bots (auto-claimed via Supabase leases).
  • Four small commands: /start, /whoami, /echo, /roll, /uptime.
  • Owner-only access control (each bot answers only its registered
    Telegram user id).
  • Health probe that always returns "ok" — replace with a real DB
    SELECT 1 in production.

Setup:
  1. Create a Supabase project → run sql/schema.sql in its SQL editor.
  2. Talk to @BotFather on Telegram → /newbot → save the token.
  3. Get your Telegram user id via @userinfobot.
  4. Insert a row in `botpool_registry` for your bot (admin step).
  5. Copy .env.example → .env, fill in the values.
  6. python examples/demo_bot.py
  7. Open Telegram, message your bot: /start, /echo hello, /roll 6, /whoami.

Run a SECOND laptop with the same credentials and you'll see the lease
fail over from one to the other when you Ctrl+C.
"""

from __future__ import annotations

import asyncio
import datetime
import os
import random
import sys

from dotenv import load_dotenv

# Make `botpool` importable when running this file directly.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from botpool import BotPool, BotSpec  # noqa: E402
from botpool.supabase_client import SupabaseClient  # noqa: E402


load_dotenv()

SUPABASE_URL      = os.environ["SUPABASE_URL"]
SUPABASE_ANON_KEY = os.environ["SUPABASE_ANON_KEY"]
LAPTOP_LABEL      = os.getenv("LAPTOP_LABEL") or os.getenv("USER") or "demo"


def health_probe() -> tuple[bool, str]:
    """Return (healthy, info). In production do a real DB SELECT 1 here.

    For the demo we always say healthy so the lease tick proceeds.
    """
    return True, "demo: always healthy"


# ── Build the pool ───────────────────────────────────────────────────────────

sb   = SupabaseClient(url=SUPABASE_URL, anon_key=SUPABASE_ANON_KEY)
pool = BotPool(supabase=sb, health_probe=health_probe, label=LAPTOP_LABEL)


@pool.handler_setup
async def setup(spec: BotSpec, app) -> None:
    """Wire commands onto each bot's Application instance.

    Note: the same `setup` runs for every bot the laptop ends up holding,
    so handlers can use `spec.name` / `spec.owner_tg_id` to behave
    differently per bot if you want.
    """
    from telegram import BotCommand
    from telegram.ext import CommandHandler

    # ── Helpers ────────────────────────────────────────────────────────────
    started_at = datetime.datetime.utcnow()

    def _owner_only(update) -> bool:
        u = update.effective_user
        return u is not None and u.id == spec.owner_tg_id

    # ── Commands ───────────────────────────────────────────────────────────
    async def cmd_start(update, ctx):
        if not _owner_only(update):
            await update.message.reply_text("🚫 <b>Access denied</b>")
            return
        await update.message.reply_text(
            f"👋 Hi <b>{update.effective_user.first_name}</b>\n"
            f"You're talking to bot <b>{spec.name or spec.id}</b>.\n"
            f"Try /whoami, /echo hi, /roll 6, /uptime."
        )

    async def cmd_whoami(update, ctx):
        if not _owner_only(update):
            await update.message.reply_text("🚫 <b>Access denied</b>")
            return
        u = update.effective_user
        await update.message.reply_text(
            f"🪪 <b>You</b>\n"
            f"  id:       <code>{u.id}</code>\n"
            f"  username: <code>{u.username or '—'}</code>\n"
            f"  name:     <code>{u.first_name or '—'}</code>\n"
            f"\n"
            f"📦 <b>Bot</b>\n"
            f"  name: <code>{spec.name or '—'}</code>\n"
            f"  id:   <code>{spec.id}</code>"
        )

    async def cmd_echo(update, ctx):
        if not _owner_only(update):
            await update.message.reply_text("🚫 <b>Access denied</b>")
            return
        msg = " ".join(ctx.args) if ctx.args else ""
        if not msg:
            await update.message.reply_text("Usage: <code>/echo your text here</code>")
            return
        # Plain reply — no parse_mode needed because Defaults already set it.
        # User text is reflected verbatim inside <code> so HTML in it is escaped.
        from html import escape
        await update.message.reply_text(f"🗣 <code>{escape(msg)}</code>")

    async def cmd_roll(update, ctx):
        if not _owner_only(update):
            await update.message.reply_text("🚫 <b>Access denied</b>")
            return
        sides = 6
        if ctx.args:
            try:
                sides = max(2, min(int(ctx.args[0]), 1000))
            except ValueError:
                pass
        result = random.randint(1, sides)
        await update.message.reply_text(
            f"🎲 d{sides} → <b>{result}</b>"
        )

    async def cmd_uptime(update, ctx):
        if not _owner_only(update):
            await update.message.reply_text("🚫 <b>Access denied</b>")
            return
        delta = datetime.datetime.utcnow() - started_at
        secs  = int(delta.total_seconds())
        h, r  = divmod(secs, 3600)
        m, s  = divmod(r, 60)
        await update.message.reply_text(
            f"⏱ Uptime <b>{h:02d}:{m:02d}:{s:02d}</b>\n"
            f"Holding lease since this laptop took over."
        )

    app.add_handler(CommandHandler("start",  cmd_start))
    app.add_handler(CommandHandler("whoami", cmd_whoami))
    app.add_handler(CommandHandler("echo",   cmd_echo))
    app.add_handler(CommandHandler("roll",   cmd_roll))
    app.add_handler(CommandHandler("uptime", cmd_uptime))

    # Pretty / hint menu in Telegram clients.
    try:
        await app.bot.set_my_commands([
            BotCommand("start",  "Greeting"),
            BotCommand("whoami", "Show your Telegram user info"),
            BotCommand("echo",   "Echo back your message"),
            BotCommand("roll",   "Roll a die: /roll 20"),
            BotCommand("uptime", "How long this laptop has been running the bot"),
        ])
    except Exception:
        pass


# ── Run ───────────────────────────────────────────────────────────────────────

def main() -> None:
    pool.start()
    print(f"[botpool] joined as laptop_id={pool.lease_manager.laptop_id}")
    print("[botpool] press Ctrl+C to leave the pool and exit.")
    try:
        # Park the main thread; lease + bots run in background threads.
        import threading
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        print("[botpool] stopping…")
        pool.stop()


if __name__ == "__main__":
    main()
