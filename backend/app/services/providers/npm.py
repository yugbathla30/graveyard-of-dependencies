"""npm registry provider."""
from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import quote

from .base import ResponseTooLarge
from .bigjson import slim_npm
from .http import HttpClient

REGISTRY = "https://registry.npmjs.org"


def _enc(name: str) -> str:
    return quote(name, safe="@")  # "@scope/name" -> "@scope%2Fname"


class NpmProvider:
    def __init__(self, http: HttpClient, base_url: str = REGISTRY, max_bytes: int = 120_000_000):
        self._http = http
        self._base = base_url.rstrip("/")
        self._max_bytes = max_bytes

    async def fetch(self, name: str) -> Dict[str, Any]:
        """The packument (big ones hold only the fields the app reads). Beyond ``max_bytes`` it degrades to the
        ``/latest`` manifest (``_partial: True``)."""
        try:
            return await self._http.get_json(f"{self._base}/{_enc(name)}", max_bytes=self._max_bytes, slim=slim_npm)
        except ResponseTooLarge:
            latest = await self._http.get_json(f"{self._base}/{_enc(name)}/latest", max_bytes=2_000_000)
            version = latest.get("version")
            return {
                "_partial": True,
                "name": latest.get("name", name),
                "description": latest.get("description"),
                "keywords": latest.get("keywords"),
                "license": latest.get("license"),
                "repository": latest.get("repository"),
                "homepage": latest.get("homepage"),
                "dist-tags": {"latest": version},
                "versions": {version: latest},
            }

    async def search(self, keyword: str, size: int = 10) -> List[Dict[str, Any]]:
        """Registry search by keyword; returns the ``package`` objects of the hits."""
        data = await self._http.get_json(
            f"{self._base}/-/v1/search", params={"text": f"keywords:{keyword}", "size": size}, max_bytes=2_000_000
        )
        return [o["package"] for o in (data or {}).get("objects", []) if isinstance(o, dict) and o.get("package")]
