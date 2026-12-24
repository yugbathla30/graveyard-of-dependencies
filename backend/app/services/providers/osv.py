"""OSV.dev vulnerability provider."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from app.domain import Vulnerability

from .base import ProviderError
from .http import HttpClient

OSV = "https://api.osv.dev"
ECOSYSTEM_NAMES = {"npm": "npm", "pypi": "PyPI"}
BATCH_SIZE = 500
LRU_SIZE = 2000

Key = Tuple[str, str, str]


class OsvProvider:
    def __init__(self, http: HttpClient, base_url: str = OSV, detail_concurrency: int = 8):
        self._http = http
        self._base = base_url.rstrip("/")
        self._sem = asyncio.Semaphore(detail_concurrency)
        self._cache: "OrderedDict[str, Optional[dict]]" = OrderedDict()

    def _cache_get(self, vid: str) -> Optional[dict]:
        doc = self._cache.get(vid)
        if doc is not None:
            self._cache.move_to_end(vid)
        return doc

    def _cache_put(self, vid: str, doc: dict) -> None:
        self._cache[vid] = doc
        self._cache.move_to_end(vid)
        while len(self._cache) > LRU_SIZE:
            self._cache.popitem(last=False)

    async def _detail(self, vid: str) -> Optional[dict]:
        cached = self._cache_get(vid)
        if cached is not None:
            return cached
        async with self._sem:
            try:
                doc = await self._http.get_json(f"{self._base}/v1/vulns/{quote(vid, safe='')}", max_bytes=2_000_000)
            except ProviderError:
                return None
        if isinstance(doc, dict):
            self._cache_put(vid, doc)
            return doc
        return None

    async def query(self, items: List[Key]) -> Dict[Key, List[Vulnerability]]:
        from app.services.extract import merge_duplicate_vulns, osv_extract

        todo = [(e, n, v) for (e, n, v) in items if v]
        todo = list(dict.fromkeys(todo))  # dedupe, keep order
        result: Dict[Key, List[Vulnerability]] = {k: [] for k in todo}
        hits: Dict[Key, List[str]] = {}
        for i in range(0, len(todo), BATCH_SIZE):
            chunk = todo[i:i + BATCH_SIZE]
            payload = {"queries": [
                {"package": {"name": n, "ecosystem": ECOSYSTEM_NAMES.get(e, e)}, "version": v} for (e, n, v) in chunk
            ]}
            data = await self._http.post_json(f"{self._base}/v1/querybatch", payload)
            results = (data or {}).get("results") if isinstance(data, dict) else None
            if not isinstance(results, list) or len(results) != len(chunk):
                raise ProviderError("osv.dev returned an unexpected batch response")
            for key, res in zip(chunk, results):
                ids = [v["id"] for v in ((res or {}).get("vulns") or []) if isinstance(v, dict) and v.get("id")]
                if ids:
                    hits[key] = list(dict.fromkeys(ids))
        unique_ids = list(dict.fromkeys(i for ids in hits.values() for i in ids))
        docs = dict(zip(unique_ids, await asyncio.gather(*(self._detail(i) for i in unique_ids))))
        for key, ids in hits.items():
            eco, name, version = key
            for vid in ids:
                doc = docs.get(vid)
                if doc is None:  # detail unavailable: keep the finding, severity unknown
                    result[key].append(Vulnerability(id=vid, url=f"https://osv.dev/vulnerability/{vid}"))
                elif not doc.get("withdrawn"):
                    result[key].append(osv_extract(doc, ECOSYSTEM_NAMES.get(eco, eco), name, version))
            result[key] = merge_duplicate_vulns(result[key])
        return result
