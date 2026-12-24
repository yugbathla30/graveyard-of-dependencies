"""Hardened async HTTP client: host allowlist, retries with backoff, size caps, rate-limit handling."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Awaitable, Callable, Dict, Iterator, Optional

import httpx

from .base import BadCredentials, NotFound, ProviderError, RateLimited, ResponseTooLarge
from .bigjson import unpack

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
MAX_PAUSE = 60.0  # what GitHub usually asks for after a burst of requests
_QUICK = 100_000  # compressed bytes that are decoded fast enough not to hold up other requests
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
                       params: Optional[Dict[str, Any]] = None, max_bytes: int = 30_000_000,
                       slim: Optional[Callable[[Iterator[bytes]], Any]] = None) -> Any:
        """``slim`` decodes a record that may be very big piece by piece (see ``bigjson``)."""
        if slim is None:
            body, _ = await self._request("GET", url, headers=headers, params=params, max_bytes=max_bytes)
            return self._decode(body)
        body, hdrs = await self._request("GET", url, headers={**(headers or {}), "Accept-Encoding": "gzip"}, params=params,
                                         max_bytes=max_bytes, packed=True)
        pieces = unpack(body, hdrs.get("content-encoding"), max_bytes)
        try:
            # The largest records take a second or two.
            return slim(pieces) if len(body) <= _QUICK else await asyncio.to_thread(slim, pieces)
        except ValueError:
            raise ProviderError("upstream returned invalid JSON") from None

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
    def _decode(body: "bytes | bytearray") -> Any:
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
                       max_bytes: int, packed: bool = False) -> "tuple[bytearray, httpx.Headers]":
        """``packed`` returns the body as it was sent, still compressed."""
        u = self._check_url(url)
        last_err: Optional[ProviderError] = None
        redirects = 0
        attempt = -1
        while attempt < MAX_ATTEMPTS - 1:
            attempt += 1
            delay = BACKOFF_BASE * (2 ** attempt)
            try:
                status, hdrs, body = await self._once(method, u, headers, params, json_body, max_bytes, packed)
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
                if status == 401:
                    raise BadCredentials(f"{u.host}: HTTP 401")
                ra = _retry_after_seconds(hdrs.get("retry-after"))
                # A 403 with Retry-After is GitHub's request for a pause after a burst of requests, not a refusal.
                pause = status == 403 and ra is not None
                if status not in RETRY_STATUSES and not pause:
                    raise ProviderError(f"{u.host}: HTTP {status}")
                if ra is not None:
                    delay = min(ra, MAX_PAUSE if pause else MAX_BACKOFF)
                if status in (403, 429):
                    last_err = RateLimited(f"{u.host}: HTTP {status}", _reset_at(hdrs))
                    if pause and ra > MAX_PAUSE:
                        raise last_err
                else:
                    last_err = ProviderError(f"{u.host}: HTTP {status}")
            if attempt < MAX_ATTEMPTS - 1:
                await self._sleep(delay)
        assert last_err is not None
        raise last_err

    async def _once(self, method, u: httpx.URL, headers, params, json_body, max_bytes, packed):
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
            body = bytearray()
            # Counting unpacked bytes stops decompression bombs. For a packed body, ``unpack`` does that.
            async for chunk in resp.aiter_raw() if packed else resp.aiter_bytes():
                if len(body) + len(chunk) > max_bytes:
                    raise ResponseTooLarge(f"{u.host}: response larger than {max_bytes} bytes")
                body += chunk
            return resp.status_code, resp.headers, body
