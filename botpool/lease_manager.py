"""
LeaseManager — Supabase-coordinated lease loop.

Each laptop runs one LeaseManager. On a 20-second tick it:

    1. Probes its own health (caller-provided callable).
    2. Heartbeats its row in `botpool_status`.
    3. Reads everyone else's status + the current leases.
    4. Reaps expired leases (60s TTL).
    5. Decides which bots THIS laptop should hold:
         • The bot's owner_laptop = me, AND I'm healthy.   ← always claim
         • The bot's owner_laptop is unhealthy/offline,
           AND I'm healthy, AND the lease is free.         ← orphan claim
    6. Releases bots I shouldn't hold (owner is back).
    7. Claims new bots via INSERT (unique constraint on bot_id
       acts as an atomic leader-election).

The LeaseManager doesn't run any bot itself — it just exposes
`desired_bot_ids()` to the BotPool runtime.
"""

from __future__ import annotations

import datetime as _dt
import os
import secrets
import socket
import threading
import urllib.parse
from typing import Callable, Iterable

from .supabase_client import SupabaseClient


# ── Laptop identity ──────────────────────────────────────────────────────────

def _state_dir() -> str:
    """`~/.botpool/` — created on first call."""
    d = os.path.join(os.path.expanduser("~"), ".botpool")
    os.makedirs(d, exist_ok=True)
    return d


def _laptop_id_path() -> str:
    return os.path.join(_state_dir(), "laptop_id.txt")


def get_laptop_id() -> str:
    """Stable per-laptop id: ``<hostname>-<random4>``.

    Stored once in ``~/.botpool/laptop_id.txt``; reused thereafter.
    Survives reboots, OS reinstalls (if you back it up), and is unique
    even when two machines share a hostname.
    """
    p = _laptop_id_path()
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                value = f.read().strip()
            if value:
                return value
        except OSError:
            pass
    host = "".join(c for c in (socket.gethostname() or "laptop")
                   if c.isalnum() or c in "-_")[:32] or "laptop"
    suffix = secrets.token_hex(2)   # 4 hex chars
    laptop_id = f"{host}-{suffix}"
    try:
        with open(p, "w", encoding="utf-8") as f:
            f.write(laptop_id)
    except OSError:
        pass
    return laptop_id


# ── Time helpers ─────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return _dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"


def _expires_iso(ttl_seconds: int) -> str:
    return (_dt.datetime.utcnow()
            + _dt.timedelta(seconds=ttl_seconds)
            ).isoformat(timespec="seconds") + "Z"


def _parse_iso(s: str | None) -> _dt.datetime | None:
    """Parse a Supabase timestamptz into a *naive* UTC datetime.

    Supabase returns ``...+00:00``; we strip tzinfo so subtraction with
    ``datetime.utcnow()`` works without TypeError.
    """
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    try:
        dt = _dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(_dt.timezone.utc).replace(tzinfo=None)
    return dt


# ── LeaseManager ─────────────────────────────────────────────────────────────

HealthProbe = Callable[[], "tuple[bool, str]"]


class LeaseManager:
    """Coordinates which bots run on this laptop via Supabase leases.

    Args:
        supabase: a SupabaseClient
        health_probe: callable returning (healthy, info_string).
        label: human-friendly name shown in admin dashboards.
        on_state_change: optional callback fired after each tick
            (UIs subscribe so they can repaint).
        heartbeat_interval: seconds between ticks (default 20).
        lease_ttl: seconds before a missed heartbeat expires (default 60).
    """

    DEFAULT_HEARTBEAT = 20
    DEFAULT_TTL       = 60

    def __init__(
        self,
        supabase: SupabaseClient,
        *,
        health_probe: HealthProbe,
        label: str = "",
        on_state_change: Callable[[], None] | None = None,
        heartbeat_interval: int = DEFAULT_HEARTBEAT,
        lease_ttl: int = DEFAULT_TTL,
    ):
        self.sb         = supabase
        self.laptop_id  = get_laptop_id()
        self.label      = label or self.laptop_id
        self._probe     = health_probe
        self._on_change = on_state_change
        self.heartbeat_interval = heartbeat_interval
        self.lease_ttl  = lease_ttl

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

        # Cached state — read by BotPool / UI via desired_bot_ids() or snapshot().
        self._desired_ids: set[int]      = set()
        self._all_bots:    list[dict]    = []
        self._all_status:  list[dict]    = []
        self._all_leases:  list[dict]    = []
        self._healthy:     bool          = False
        self._health_info: str           = ""
        self._last_tick_at:    str | None = None
        self._last_tick_error: str | None = None

    # ── Lifecycle ───────────────────────────────────────────────────────────
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self, *, release: bool = True) -> None:
        """Stop ticking. If ``release``, drop all leases held by this laptop."""
        self._stop.set()
        if release:
            try:
                self._release_all_my_leases()
            except Exception:
                pass

    # ── Read API ────────────────────────────────────────────────────────────
    def desired_bot_ids(self) -> set[int]:
        with self._lock:
            return set(self._desired_ids)

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "laptop_id":       self.laptop_id,
                "label":           self.label,
                "healthy":         self._healthy,
                "health_info":     self._health_info,
                "desired_ids":     set(self._desired_ids),
                "all_bots":        list(self._all_bots),
                "pool_statuses":   list(self._all_status),
                "leases":          list(self._all_leases),
                "last_tick_at":    self._last_tick_at,
                "last_tick_error": self._last_tick_error,
            }

    # ── Loop ────────────────────────────────────────────────────────────────
    def _loop(self) -> None:
        # Tiny initial delay so caller-side setup can finish.
        if self._stop.wait(2):
            return
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:
                self._last_tick_error = f"tick: {exc}"
            if self._on_change:
                try: self._on_change()
                except Exception: pass
            if self._stop.wait(self.heartbeat_interval):
                return

    def _tick(self) -> None:
        # 1) Probe
        try:
            healthy, info = self._probe()
        except Exception as exc:
            healthy, info = False, f"probe error: {exc}"

        # 2) Heartbeat my pool_status row
        try:
            self.sb.upsert(
                "botpool_status",
                {
                    "laptop_id":      self.laptop_id,
                    "label":          self.label,
                    "healthy":        healthy,
                    "last_heartbeat": _now_iso(),
                    "notes":          (info or "")[:200],
                    "updated_at":     _now_iso(),
                },
                on_conflict="laptop_id",
            )
        except Exception as exc:
            self._last_tick_error = f"heartbeat: {exc}"

        # 3) Pull world
        try:
            all_rows = self.sb.get("botpool_registry?select=*")
            bots     = [r for r in all_rows if r.get("is_active") in (True, None)]
            status   = self.sb.get("botpool_status?select=*")
            leases   = self.sb.get("botpool_leases?select=*")
        except Exception as exc:
            self._last_tick_error = f"fetch: {exc}"
            return

        now = _dt.datetime.utcnow()

        # 4) Reap expired leases (skip forced — admin overrides outlive heartbeats)
        for L in leases:
            exp = _parse_iso(L.get("lease_expires"))
            if exp and exp < now and not L.get("forced"):
                try:
                    self.sb.delete(f"botpool_leases?id=eq.{L['id']}")
                except Exception:
                    pass
        # Re-fetch leases after reaping.
        try:
            leases = self.sb.get("botpool_leases?select=*")
        except Exception:
            pass

        leases_by_bot = {L["bot_id"]: L for L in leases}
        status_by_id  = {s["laptop_id"]: s for s in status}

        def is_healthy(laptop_id: str | None) -> bool:
            if not laptop_id:
                return False
            s = status_by_id.get(laptop_id)
            if not s or not s.get("healthy"):
                return False
            hb = _parse_iso(s.get("last_heartbeat"))
            return bool(hb and (now - hb).total_seconds() < self.lease_ttl)

        # 5) Decide what I should hold.
        wanted: set[int] = set()
        for b in bots:
            bid   = b["id"]
            owner = b.get("owner_laptop") or ""
            existing = leases_by_bot.get(bid)

            # Forced lease wins — only the forced laptop runs the bot.
            if existing and existing.get("forced"):
                if existing["laptop_id"] == self.laptop_id:
                    wanted.add(bid)
                continue

            if owner == self.laptop_id:
                if healthy:
                    wanted.add(bid)
                continue

            # Orphan claim — only when I'm healthy AND owner isn't.
            if not healthy:
                continue
            if is_healthy(owner):
                continue
            wanted.add(bid)

        # 6) Release leases I shouldn't hold.
        my_current = [L for L in leases if L["laptop_id"] == self.laptop_id]
        for L in my_current:
            if L.get("forced"):
                continue
            if L["bot_id"] not in wanted:
                try:
                    self.sb.delete(f"botpool_leases?id=eq.{L['id']}")
                except Exception:
                    pass

        # 7) Heartbeat leases I'm keeping.
        for L in my_current:
            if L["bot_id"] in wanted:
                try:
                    self.sb.patch(
                        f"botpool_leases?id=eq.{L['id']}",
                        {
                            "lease_expires":  _expires_iso(self.lease_ttl),
                            "last_heartbeat": _now_iso(),
                        },
                    )
                except Exception:
                    pass

        # 8) Claim new wanted bots.
        my_bot_ids = {L["bot_id"] for L in my_current}
        confirmed  = set(my_bot_ids & wanted)
        claim_errors: list[str] = []
        for bid in (wanted - my_bot_ids):
            if bid in leases_by_bot:
                continue   # leased elsewhere, don't steal
            try:
                self.sb.post(
                    "botpool_leases",
                    {
                        "bot_id":         bid,
                        "laptop_id":      self.laptop_id,
                        "lease_expires":  _expires_iso(self.lease_ttl),
                        "last_heartbeat": _now_iso(),
                        "forced":         False,
                    },
                )
                confirmed.add(bid)
            except Exception as exc:
                # Lost the race, RLS rejected, etc.
                claim_errors.append(f"claim {bid}: {str(exc)[:80]}")

        # 8b) Re-fetch so the snapshot reflects what we just wrote.
        try:
            leases = self.sb.get("botpool_leases?select=*")
        except Exception:
            pass

        # 9) Persist.
        with self._lock:
            self._healthy        = healthy
            self._health_info    = info
            self._desired_ids    = confirmed
            self._all_bots       = bots
            self._all_status     = status
            self._all_leases     = leases
            self._last_tick_at   = _now_iso()
            self._last_tick_error = "; ".join(claim_errors) if claim_errors else None

    # ── Helpers ─────────────────────────────────────────────────────────────
    def _release_all_my_leases(self) -> None:
        try:
            mine = self.sb.get(
                f"botpool_leases?laptop_id=eq."
                f"{urllib.parse.quote(self.laptop_id)}&select=id"
            )
        except Exception:
            return
        for L in mine:
            try:
                self.sb.delete(f"botpool_leases?id=eq.{L['id']}")
            except Exception:
                pass


# ── Admin overrides (optional) ───────────────────────────────────────────────

def force_lease(sb: SupabaseClient, bot_id: int, target_laptop_id: str,
                *, ttl_seconds: int = 300) -> Iterable[dict]:
    """Pin a bot to a specific laptop. Subsequent reconcile cycles will respect
    the forced lease and skip normal owner-preference rules until cleared.

    Returns the inserted lease row(s).
    """
    try:
        sb.delete(f"botpool_leases?bot_id=eq.{bot_id}")
    except Exception:
        pass
    return sb.post(
        "botpool_leases",
        {
            "bot_id":         bot_id,
            "laptop_id":      target_laptop_id,
            "lease_expires":  _expires_iso(ttl_seconds),
            "last_heartbeat": _now_iso(),
            "forced":         True,
        },
    )


def clear_forced_lease(sb: SupabaseClient, bot_id: int) -> bool:
    try:
        sb.delete(f"botpool_leases?bot_id=eq.{bot_id}&forced=eq.true")
        return True
    except Exception:
        return False
