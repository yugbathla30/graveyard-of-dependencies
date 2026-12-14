"""Hardened async HTTP client: host allowlist, retries with backoff, size caps, rate-limit handling."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Awaitable, Callable, Dict, Optional

import httpx

from .base import NotFound, ProviderError, RateLimited, ResponseTooLarge

REDIRECT_STATUSES = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 3

ALLOWED_HOSTS = frozenset(
    {"registry.npmjs.org", "pypi.org", "api.github.com", "raw.githubusercontent.com", "api.osv.dev"}
)
USER_AGENT = "graveyard-of-dependencies/1.0"
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 3
BACKOFF_BASE = 0.5
MAX_BACKOFF = 30.0
_RETRY_EXC = (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError)


def _retry_after_seconds(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def _reset_at(headers: httpx.Headers) -> Optional[datetime]:
    raw = headers.get("x-ratelimit-reset")
    if raw:
        try:
            return datetime.fromtimestamp(int(raw), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            pass
    ra = _retry_after_seconds(headers.get("retry-after"))
    if ra is not None:
        return datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() + ra, tz=timezone.utc)
    return None


class HttpClient:
    def __init__(
        self,
        settings: Any = None,
        *,
        timeout: Optional[float] = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        if timeout is None:
            timeout = getattr(settings, "http_timeout", 15.0)
        self._sleep = sleep
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            http2=False,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------------ public API
    async def get_json(self, url: str, *, headers: Optional[Dict[str, str]] = None,
                       params: Optional[Dict[str, Any]] = None, max_bytes: int = 30_000_000) -> Any:
        body, _ = await self._request("GET", url, headers=headers, params=params, max_bytes=max_bytes)
        return self._decode(body)

    async def post_json(self, url: str, json: Any, *, headers: Optional[Dict[str, str]] = None,  # noqa: A002
                        max_bytes: int = 30_000_000) -> Any:
        body, _ = await self._request("POST", url, headers=headers, json_body=json, max_bytes=max_bytes)
        return self._decode(body)

    async def get_text(self, url: str, *, headers: Optional[Dict[str, str]] = None,
                       params: Optional[Dict[str, Any]] = None, max_bytes: int = 1_000_000) -> str:
        body, _ = await self._request("GET", url, headers=headers, params=params, max_bytes=max_bytes)
        return body.decode("utf-8", errors="replace")

    # ------------------------------------------------------------------ internals
    @staticmethod
    def _decode(body: bytes) -> Any:
        try:
            return json.loads(body)
        except ValueError:
            raise ProviderError("upstream returned invalid JSON") from None

    @staticmethod
    def _check_url(url: str) -> httpx.URL:
        try:
            u = httpx.URL(url)
        except Exception:
            raise ProviderError("invalid URL") from None
        if u.scheme != "https" or (u.host or "").lower() not in ALLOWED_HOSTS or u.port not in (None, 443) \
                or u.userinfo:
            raise ProviderError(f"host not allowed: {u.host}")
        return u

    async def _request(self, method: str, url: str, *, headers=None, params=None, json_body=None,
                       max_bytes: int) -> "tuple[bytes, httpx.Headers]":
        u = self._check_url(url)
        last_err: Optional[ProviderError] = None
        redirects = 0
        attempt = -1
        while attempt < MAX_ATTEMPTS - 1:
            attempt += 1
            delay = BACKOFF_BASE * (2 ** attempt)
            try:
                status, hdrs, body = await self._once(method, u, headers, params, json_body, max_bytes)
            except _RETRY_EXC as exc:
                last_err = ProviderError(f"{u.host}: request failed ({type(exc).__name__})")
            else:
                if status in REDIRECT_STATUSES:
                    # Renamed GitHub repos / non-canonical PyPI names answer with a redirect.
                    # Follow it only on the SAME host (never to another allowed host), max 3 hops.
                    redirects += 1
                    loc = hdrs.get("location")
                    if method != "GET" or not loc or redirects > MAX_REDIRECTS:
                        raise ProviderError(f"{u.host}: unexpected redirect")
                    try:
                        nxt = u.join(loc)
                    except Exception:
                        raise ProviderError(f"{u.host}: invalid redirect") from None
                    nxt = self._check_url(str(nxt))
                    if (nxt.host or "").lower() != (u.host or "").lower():
                        raise ProviderError(f"{u.host}: redirect to another host refused")
                    u, params = nxt, None
                    attempt -= 1  # a redirect is not a failed attempt
                    continue
                if status < 400:
                    return body, hdrs
                if status in (403, 429) and hdrs.get("x-ratelimit-remaining") == "0":
                    raise RateLimited(f"{u.host}: rate limit exhausted", _reset_at(hdrs))
                if status == 404:
                    raise NotFound(f"{u.host}: not found")
                if status not in RETRY_STATUSES:
                    raise ProviderError(f"{u.host}: HTTP {status}")
                ra = _retry_after_seconds(hdrs.get("retry-after"))
                if ra is not None:
                    delay = ra
                if status == 429:
                    last_err = RateLimited(f"{u.host}: HTTP 429", _reset_at(hdrs))
                else:
                    last_err = ProviderError(f"{u.host}: HTTP {status}")
            if attempt < MAX_ATTEMPTS - 1:
                await self._sleep(min(delay, MAX_BACKOFF))
        assert last_err is not None
        raise last_err

    async def _once(self, method, u: httpx.URL, headers, params, json_body, max_bytes):
        kwargs: Dict[str, Any] = {"headers": headers, "params": params}
        if json_body is not None:
            kwargs["json"] = json_body
        async with self._client.stream(method, u, **kwargs) as resp:
            if resp.is_redirect:
                return resp.status_code, resp.headers, b""
            if resp.status_code >= 400:
                return resp.status_code, resp.headers, b""  # error bodies are never read
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise ResponseTooLarge(f"{u.host}: response larger than {max_bytes} bytes")
            chunks = []
            total = 0
            async for chunk in resp.aiter_bytes():  # decoded bytes, so decompression bombs are capped too
                total += len(chunk)
                if total > max_bytes:
                    raise ResponseTooLarge(f"{u.host}: response larger than {max_bytes} bytes")
                chunks.append(chunk)
            return resp.status_code, resp.headers, b"".join(chunks)
