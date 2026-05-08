"""
Tiny Supabase REST wrapper.

We only need PostgREST CRUD (no realtime, no storage, no auth) — so we use
urllib instead of pulling the supabase-py SDK as a dependency. ~80 lines,
zero magic.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any


class SupabaseClient:
    """Minimal Supabase REST client.

    Args:
        url: e.g. ``https://<project>.supabase.co``
        anon_key: the project's anon public key
        timeout: request timeout in seconds
    """

    def __init__(self, url: str, anon_key: str, *, timeout: float = 10.0):
        if not url or not anon_key:
            raise ValueError("Supabase URL and anon key are required.")
        self._url      = url.rstrip("/")
        self._key      = anon_key
        self._timeout  = timeout

    # ── Internals ───────────────────────────────────────────────────────────
    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {
            "apikey":        self._key,
            "Authorization": f"Bearer {self._key}",
            "Content-Type":  "application/json",
        }
        if extra:
            h.update(extra)
        return h

    def _request(self, method: str, path: str, *,
                 body: Any = None,
                 prefer: str | None = None) -> Any:
        full_url = f"{self._url}/rest/v1/{path}"
        data = json.dumps(body).encode() if body is not None else None
        extra = {"Prefer": prefer} if prefer else None
        req = urllib.request.Request(
            full_url, data=data, method=method,
            headers=self._headers(extra))
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            payload = resp.read().decode()
            if not payload:
                return []
            try:
                return json.loads(payload)
            except json.JSONDecodeError:
                return payload

    # ── Public API ──────────────────────────────────────────────────────────
    def get(self, path: str) -> Any:
        """SELECT — `path` is the PostgREST query string after /rest/v1/."""
        return self._request("GET", path)

    def post(self, path: str, body: Any,
             *, return_repr: bool = True) -> Any:
        """INSERT."""
        prefer = "return=representation" if return_repr else None
        return self._request("POST", path, body=body, prefer=prefer)

    def patch(self, path: str, body: Any) -> Any:
        """UPDATE."""
        return self._request("PATCH", path, body=body,
                             prefer="return=representation")

    def delete(self, path: str) -> Any:
        return self._request("DELETE", path)

    def upsert(self, path: str, body: Any, *, on_conflict: str) -> Any:
        """INSERT ... ON CONFLICT ... DO UPDATE."""
        sep = "&" if "?" in path else "?"
        full = f"{path}{sep}on_conflict={urllib.parse.quote(on_conflict)}"
        return self._request(
            "POST", full, body=body,
            prefer="resolution=merge-duplicates,return=representation")
