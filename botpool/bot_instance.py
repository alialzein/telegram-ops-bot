"""
BotInstance — one running bot. Owns its own asyncio loop in a daemon thread.

The BotPool keeps a dict of {bot_id: BotInstance} and starts/stops them
according to the LeaseManager's reconcile decisions.

Each instance shares the same handler-registration callable (provided by
the BotPool), so all bots in the pool expose the same /commands.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Awaitable, Callable, Optional


@dataclass
class BotSpec:
    """Static description of a bot in the pool. Maps to one Telegram token."""

    id: int                       # primary key in botpool_registry
    token: str                    # Telegram bot token
    owner_tg_id: int              # only this Telegram user id may issue commands
    name: str = ""                # human-friendly label, e.g. "alice"
    owner_laptop: str | None = None
    extras: dict = field(default_factory=dict)   # free-form per-app data


# Type for the user-supplied command-registration hook. The pool calls this
# with a BotSpec + the python-telegram-bot Application instance.
HandlerSetup = Callable[["BotSpec", "object"], Awaitable[None]]


class BotInstance:
    """Runs one Telegram bot in its own asyncio loop on a daemon thread."""

    def __init__(self, spec: BotSpec, handler_setup: HandlerSetup):
        self.spec = spec
        self._setup = handler_setup
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._app = None
        self._running = False
        self._last_error: str | None = None
        self._started_at: datetime | None = None

    # ── Read API ────────────────────────────────────────────────────────────
    @property
    def running(self) -> bool:
        return self._running

    @property
    def last_error(self) -> str | None:
        return self._last_error

    @property
    def started_at(self) -> datetime | None:
        return self._started_at

    # ── Lifecycle ───────────────────────────────────────────────────────────
    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True
            self._last_error = None
            self._thread = threading.Thread(target=self._thread_main, daemon=True)
            self._running = True
            self._started_at = datetime.utcnow()
            self._thread.start()
        return True

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return
            try:
                if self._loop and self._app:
                    asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
            except Exception:
                pass

    async def _shutdown(self) -> None:
        try:
            if self._app and self._app.updater and self._app.updater.running:
                await self._app.updater.stop()
            if self._app and self._app.running:
                await self._app.stop()
            if self._app:
                await self._app.shutdown()
        except Exception:
            pass
        if self._loop:
            self._loop.call_soon_threadsafe(self._loop.stop)

    # ── Loop body ───────────────────────────────────────────────────────────
    def _thread_main(self) -> None:
        # Imports are local so the rest of `botpool` stays importable
        # in environments where python-telegram-bot is missing
        # (e.g. for the LeaseManager unit tests).
        from telegram          import LinkPreviewOptions
        from telegram.constants import ParseMode
        from telegram.ext      import Application, Defaults

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop

        defaults = Defaults(
            parse_mode=ParseMode.HTML,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        app = Application.builder().token(self.spec.token).defaults(defaults).build()
        self._app = app

        async def _runner():
            await self._setup(self.spec, app)
            await app.initialize()
            await app.start()
            await app.updater.start_polling(drop_pending_updates=True)

        try:
            loop.run_until_complete(_runner())
            loop.run_forever()
        except Exception as exc:
            self._last_error = str(exc)
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            loop.close()
            self._running = False
