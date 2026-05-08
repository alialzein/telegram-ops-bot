"""
botpool — multi-bot Telegram framework with Supabase-coordinated leasing.

Public API:

    from botpool import BotPool, BotSpec, register_command, register_template

    pool = BotPool(supabase_url=..., supabase_key=...)
    pool.register_bot(BotSpec(token=..., owner_tg_id=..., name="alice"))
    pool.start()         # begins lease loop, claims & runs assigned bots

See examples/demo_bot.py for a working example.
"""

from .bot_pool       import BotPool
from .bot_instance   import BotSpec
from .lease_manager  import LeaseManager, get_laptop_id
from .conversation   import ConversationStore, ConversationState
from .supabase_client import SupabaseClient

__all__ = [
    "BotPool",
    "BotSpec",
    "LeaseManager",
    "get_laptop_id",
    "ConversationStore",
    "ConversationState",
    "SupabaseClient",
]

__version__ = "0.1.0"
