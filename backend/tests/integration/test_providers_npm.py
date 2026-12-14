from __future__ import annotations

import httpx
import pytest
import respx

from app.services.providers.base import NotFound
from app.services.providers.http import HttpClient
from app.services.providers.npm import NpmProvider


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
