from __future__ import annotations

import pytest
import respx

from app.services.providers.base import NotFound
from app.services.providers.http import HttpClient
from app.services.providers.pypi import PypiProvider


@pytest.fixture
async def pypi():
    http = HttpClient()
    yield PypiProvider(http)
    await http.aclose()


@respx.mock
async def test_fetch(pypi):
    route = respx.get("https://pypi.org/pypi/requests/json").respond(200, json={"info": {"name": "requests"}})
    assert (await pypi.fetch("requests"))["info"]["name"] == "requests"
    assert route.called


@respx.mock
async def test_fetch_404(pypi):
    respx.get("https://pypi.org/pypi/zzz/json").respond(404)
    with pytest.raises(NotFound):
        await pypi.fetch("zzz")


@respx.mock
async def test_name_is_quoted(pypi):
    route = respx.get(url__regex=r"https://pypi\.org/.*").respond(200, json={})
    await pypi.fetch("a/../b")
    assert b"/pypi/a%2F..%2Fb/json" == route.calls[0].request.url.raw_path
