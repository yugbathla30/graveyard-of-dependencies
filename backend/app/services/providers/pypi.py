"""PyPI JSON API provider."""
from __future__ import annotations

from typing import Any, Dict
from urllib.parse import quote

from .bigjson import slim_pypi
from .http import HttpClient

PYPI = "https://pypi.org"


class PypiProvider:
    def __init__(self, http: HttpClient, base_url: str = PYPI, max_bytes: int = 120_000_000):
        self._http = http
        self._base = base_url.rstrip("/")
        self._max_bytes = max_bytes

    async def fetch(self, name: str) -> Dict[str, Any]:
        return await self._http.get_json(f"{self._base}/pypi/{quote(name, safe='')}/json", max_bytes=self._max_bytes,
                                         slim=slim_pypi)
