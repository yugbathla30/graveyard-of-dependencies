"""Runtime configuration read from environment variables.

All variables use the ``GRAVEYARD_`` prefix except ``GITHUB_TOKEN`` and ``DATABASE_URL``.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Mapping, Optional

APP_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = APP_DIR.parent

VERSION = "1.0.0"
_SECRET_FIELDS = ("github_token", "api_token")


@dataclass
class Settings:
    database_url: str = "sqlite:///./data/graveyard.db"
    github_token: Optional[str] = None
    api_token: Optional[str] = None
    cache_ttl_hours: float = 24
    max_upload_bytes: int = 1_000_000
    max_files: int = 10
    scan_concurrency: int = 2
    fetch_concurrency: int = 8
    http_timeout: float = 15.0
    max_dependencies: int = 500
    transitive_depth: int = 2
    max_graph_nodes: int = 400
    rate_limit_per_min: int = 10
    monitor_poll_seconds: float = 300
    osv_enabled: bool = True
    static_dir: Optional[str] = str(APP_DIR / "static")
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Settings":
        """Build settings from ``env`` (defaults to ``os.environ``). Bad values fall back to defaults."""
        env = os.environ if env is None else env
        s = cls()

        def raw(name: str) -> Optional[str]:
            v = env.get(name)
            if v is None:
                return None
            v = v.strip()
            return v or None

        def num(attr: str, name: str, kind: type, minimum: float = 0) -> None:
            v = raw("GRAVEYARD_" + name)
            if v is None:
                return
            try:
                parsed = kind(v)
            except ValueError:
                return
            if parsed < minimum:
                return
            setattr(s, attr, parsed)

        if raw("DATABASE_URL"):
            s.database_url = raw("DATABASE_URL")  # type: ignore[assignment]
        s.github_token = raw("GITHUB_TOKEN")
        s.api_token = raw("GRAVEYARD_API_TOKEN")
        num("cache_ttl_hours", "CACHE_TTL_HOURS", float)
        num("max_upload_bytes", "MAX_UPLOAD_BYTES", int, 1)
        num("max_files", "MAX_FILES", int, 1)
        num("scan_concurrency", "SCAN_CONCURRENCY", int, 1)
        num("fetch_concurrency", "FETCH_CONCURRENCY", int, 1)
        num("http_timeout", "HTTP_TIMEOUT", float, 0.1)
        num("max_dependencies", "MAX_DEPENDENCIES", int, 1)
        num("transitive_depth", "TRANSITIVE_DEPTH", int, 0)
        num("max_graph_nodes", "MAX_GRAPH_NODES", int, 1)
        num("rate_limit_per_min", "RATE_LIMIT_PER_MIN", int, 1)
        num("monitor_poll_seconds", "MONITOR_POLL_SECONDS", float, 0.01)
        osv = raw("GRAVEYARD_OSV_ENABLED")
        if osv is not None:
            s.osv_enabled = osv.lower() in {"1", "true", "yes", "on"}
        if raw("GRAVEYARD_STATIC_DIR"):
            s.static_dir = raw("GRAVEYARD_STATIC_DIR")
        if raw("GRAVEYARD_LOG_LEVEL"):
            s.log_level = raw("GRAVEYARD_LOG_LEVEL").upper()  # type: ignore[union-attr]
        return s

    def __repr__(self) -> str:  # never leak tokens
        parts = []
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name in _SECRET_FIELDS and v:
                v = "***"
            parts.append(f"{f.name}={v!r}")
        return "Settings(" + ", ".join(parts) + ")"

    __str__ = __repr__
