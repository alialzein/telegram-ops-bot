"""
BotPool — the public entry point. Wires LeaseManager + BotInstance.

Typical usage:

    from botpool import BotPool, BotSpec
    from botpool.supabase_client import SupabaseClient

    sb   = SupabaseClient(url=..., anon_key=...)
    pool = BotPool(supabase=sb, health_probe=lambda: (True, "ok"))

    @pool.handler_setup
    async def setup(spec, app):
        from telegram.ext import CommandHandler

        async def cmd_ping(update, ctx):
            await update.message.reply_text(f"pong from <b>{spec.name}</b>")

        app.add_handler(CommandHandler("ping", cmd_ping))

    pool.start()           # begins lease loop + claims/runs bots
    # ... pool.stop() to shut everything down cleanly
"""

from __future__ import annotations

import threading
from typing import Callable

from .bot_instance   import BotInstance, BotSpec, HandlerSetup
from .lease_manager  import LeaseManager
from .supabase_client import SupabaseClient


class BotPool:
    """Holds zero or more BotInstance objects, driven by a LeaseManager."""

    def __init__(
        self,
        *,
        supabase: SupabaseClient,
        health_probe: Callable[[], "tuple[bool, str]"],
        label: str = "",
        heartbeat_interval: int = 20,
        lease_ttl: int = 60,
    ):
        self._sb = supabase
        self._lm = LeaseManager(
            supabase,
            health_probe=health_probe,
            label=label,
            on_state_change=self._on_lease_tick,
            heartbeat_interval=heartbeat_interval,
            lease_ttl=lease_ttl,
        )
        self._lock = threading.Lock()
        self._instances: dict[int, BotInstance] = {}
        self._setup: HandlerSetup | None = None
        self._listeners: list[Callable[[], None]] = []
        self._reconcile_active = False

    # ── Configuration ───────────────────────────────────────────────────────
    def handler_setup(self, fn: HandlerSetup) -> HandlerSetup:
        """Decorator: register the async function that wires handlers on each
        bot's Application. Must be called BEFORE start(). Required.

        The function receives ``(spec: BotSpec, app: telegram.ext.Application)``
        and should add CommandHandlers / MessageHandlers as needed.
        """
        self._setup = fn
        return fn

    def add_listener(self, cb: Callable[[], None]) -> None:
        self._listeners.append(cb)

    def remove_listener(self, cb: Callable[[], None]) -> None:
        try:
            self._listeners.remove(cb)
        except ValueError:
            pass

    # ── Read API ────────────────────────────────────────────────────────────
    @property
    def lease_manager(self) -> LeaseManager:
        return self._lm

    @property
    def running_bot_ids(self) -> list[int]:
        with self._lock:
            return [bid for bid, inst in self._instances.items() if inst.running]

    def is_any_running(self) -> bool:
        return any(inst.running for inst in self._instances.values())

    def snapshot(self) -> dict:
        return self._lm.snapshot()

    # ── Lifecycle ───────────────────────────────────────────────────────────
    def start(self) -> None:
        if self._setup is None:
            raise RuntimeError(
                "Call @pool.handler_setup before pool.start() so we know what "
                "commands each bot should expose."
            )
        self._lm.start()
        self._notify()

    def stop(self) -> None:
        try:
            self._lm.stop(release=True)
        except Exception:
            pass
        with self._lock:
            instances = list(self._instances.values())
            self._instances.clear()
        for inst in instances:
            try: inst.stop()
            except Exception: pass
        self._notify()

    # ── Lease tick → reconcile ──────────────────────────────────────────────
    def _on_lease_tick(self) -> None:
        if self._reconcile_active:
            return
        self._reconcile_active = True
        try:
            snap = self._lm.snapshot()
            self._reconcile(snap["desired_ids"], snap["all_bots"])
        except Exception:
            pass
        finally:
            self._reconcile_active = False
            self._notify()

    def _reconcile(self, desired_ids: set[int], all_bots: list[dict]) -> None:
        bots_by_id = {b["id"]: b for b in (all_bots or [])}

        # Stop bots no longer wanted.
        with self._lock:
            current_ids = set(self._instances.keys())
        for bid in (current_ids - desired_ids):
            with self._lock:
                inst = self._instances.pop(bid, None)
            if inst:
                try: inst.stop()
                except Exception: pass

        # Start bots newly wanted.
        for bid in desired_ids:
            with self._lock:
                if bid in self._instances and self._instances[bid].running:
                    continue
            row = bots_by_id.get(bid)
            if not row:
                continue
            spec = BotSpec(
                id            = row["id"],
                token         = row["token"],
                owner_tg_id   = int(row["tg_user_id"]),
                name          = row.get("owner_name", "") or "",
                owner_laptop  = row.get("owner_laptop"),
                extras        = {k: v for k, v in row.items()
                                 if k not in {"id", "token", "tg_user_id",
                                              "owner_name", "owner_laptop"}},
            )
            inst = BotInstance(spec, handler_setup=self._setup)
            with self._lock:
                self._instances[bid] = inst
            try:
                inst.start()
            except Exception:
                pass

    # ── Listener fan-out ────────────────────────────────────────────────────
    def _notify(self) -> None:
        for cb in list(self._listeners):
            try: cb()
            except Exception: pass
