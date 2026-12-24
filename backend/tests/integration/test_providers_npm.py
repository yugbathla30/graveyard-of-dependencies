from __future__ import annotations

import gzip
import json
import zlib

import httpx
import pytest
import respx

from app.services.providers.base import NotFound, ProviderError, ResponseTooLarge
from app.services.providers.http import HttpClient
from app.services.providers.npm import NpmProvider
from app.services.providers.pypi import PypiProvider


@pytest.fixture
async def npm():
    http = HttpClient(sleep=lambda s: _noop())
    yield NpmProvider(http)
    await http.aclose()


async def _noop():
    return None


@respx.mock
async def test_fetch_full_packument(npm):
    respx.get("https://registry.npmjs.org/left-pad").respond(200, json={"name": "left-pad", "versions": {}})
    assert (await npm.fetch("left-pad"))["name"] == "left-pad"


@respx.mock
async def test_scoped_name_is_encoded(npm):
    route = respx.get(url__regex=r"https://registry\.npmjs\.org/.*").respond(200, json={"name": "@types/node"})
    await npm.fetch("@types/node")
    assert route.calls[0].request.url.raw_path == b"/@types%2Fnode"


@respx.mock
async def test_404(npm):
    respx.get("https://registry.npmjs.org/nope").respond(404, json={"error": "Not found"})
    with pytest.raises(NotFound):
        await npm.fetch("nope")


@respx.mock
async def test_too_large_falls_back_to_latest():
    http = HttpClient(sleep=lambda s: _noop())
    npm = NpmProvider(http, max_bytes=1000)
    respx.get("https://registry.npmjs.org/huge").respond(200, content=b"x" * 5000)
    latest = {"name": "huge", "version": "9.9.9", "description": "d", "dependencies": {"a": "^1"},
              "repository": {"url": "git+https://github.com/o/huge.git"}, "license": "MIT"}
    respx.get("https://registry.npmjs.org/huge/latest").respond(200, json=latest)
    doc = await npm.fetch("huge")
    await http.aclose()
    assert doc["_partial"] is True
    assert doc["dist-tags"] == {"latest": "9.9.9"}
    assert list(doc["versions"]) == ["9.9.9"] and doc["versions"]["9.9.9"]["dependencies"] == {"a": "^1"}
    assert "time" not in doc
    assert doc["repository"]["url"].endswith("huge.git")


@respx.mock
async def test_search(npm):
    route = respx.get("https://registry.npmjs.org/-/v1/search").respond(
        200, json={"objects": [{"package": {"name": "got", "description": "x", "keywords": ["http"]}}, {"bad": 1}]})
    out = await npm.search("http", size=10)
    assert [p["name"] for p in out] == ["got"]
    q = route.calls[0].request.url.params
    assert q["text"] == "keywords:http" and q["size"] == "10"


@respx.mock
async def test_a_big_record_keeps_its_history_but_not_its_weight(npm):
    """``vite``, ``next`` and ``prisma`` are over 30 MB. They used to be reduced to their latest version."""
    filler = {"dist": {"signatures": "x" * 60_000}}
    versions = {f"1.{i}.0": {"version": f"1.{i}.0", "dependencies": {"esbuild": f"^0.{i}.0"}, **filler} for i in range(100)}
    doc = {"name": "vite", "dist-tags": {"latest": "1.99.0"}, "versions": versions, "time": {v: "2026-01-01T00:00:00Z" for v in versions}}
    respx.get("https://registry.npmjs.org/vite").respond(200, json=doc)
    got = await npm.fetch("vite")
    assert "_partial" not in got and len(got["versions"]) == len(got["time"]) == 100
    assert got["versions"]["1.7.0"] == {"version": "1.7.0", "dependencies": {"esbuild": "^0.7.0"}}


def packed(doc, encoding="gzip") -> httpx.Response:
    raw = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
    return httpx.Response(200, headers={"content-encoding": encoding}, content=gzip.compress(raw) if encoding == "gzip" else zlib.compress(raw))


@respx.mock
@pytest.mark.parametrize("encoding", ["gzip", "deflate"])
async def test_records_stay_compressed_until_they_are_read(npm, encoding):
    versions = {f"1.{i}.0": {"version": f"1.{i}.0", "dependencies": {"esbuild": "^0.21.0"}, "readme": f"é{i}" * 5000} for i in range(300)}
    route = respx.get("https://registry.npmjs.org/vite").mock(return_value=packed({"name": "vite", "versions": versions}, encoding))
    got = await npm.fetch("vite")
    assert route.calls[0].request.headers["accept-encoding"] == "gzip"
    assert list(got["versions"]) == list(versions) and got["versions"]["1.299.0"] == {"version": "1.299.0", "dependencies": {"esbuild": "^0.21.0"}}
    ranges = {id(v["dependencies"]["esbuild"]) for v in got["versions"].values()}
    assert len(ranges) == 1  # one text, not three hundred equal ones


@respx.mock
async def test_the_size_limit_counts_unpacked_bytes():
    http = HttpClient(sleep=lambda s: _noop())
    npm = NpmProvider(http, max_bytes=1_000_000)
    raw = b'{"name": "' + b"a" * 5_000_000 + b'"}'
    assert len(gzip.compress(raw)) < 10_000
    bomb = packed(raw)
    respx.get("https://registry.npmjs.org/bomb").mock(return_value=bomb)
    respx.get("https://registry.npmjs.org/bomb/latest").respond(200, json={"name": "bomb", "version": "1.0.0"})
    assert (await npm.fetch("bomb"))["_partial"] is True
    respx.get("https://pypi.org/pypi/bomb/json").mock(return_value=bomb)
    with pytest.raises(ResponseTooLarge):
        await PypiProvider(http, max_bytes=1_000_000).fetch("bomb")
    await http.aclose()


@respx.mock
async def test_broken_answers_are_reported(npm):
    whole = gzip.compress(json.dumps({"versions": {str(i): "x" * 50 for i in range(9000)}}).encode())
    cases = [(b"{", {}), (b'{"versions": {' + b" " * 5_000_000, {}), (whole[:-2000], {"content-encoding": "gzip"}),
             (b"\x1f\x8b" + b"damaged" * 50, {"content-encoding": "gzip"}), (b"plain", {"content-encoding": "gzip"})]
    for url, fetch in (("https://registry.npmjs.org/x", npm.fetch), ("https://pypi.org/pypi/x/json", PypiProvider(npm._http).fetch)):
        for content, headers in cases:
            respx.get(url).mock(return_value=httpx.Response(200, headers=headers, stream=Stream(content)))
            with pytest.raises(ProviderError, match="invalid JSON"):
                await fetch("x")
        respx.get(url).mock(return_value=httpx.Response(200, headers={"content-encoding": "br"}, stream=Stream(b"x")))
        with pytest.raises(ProviderError, match="content encoding"):
            await fetch("x")


class Stream(httpx.AsyncByteStream):
    def __init__(self, content: bytes):
        self.content = content

    async def __aiter__(self):
        yield self.content
