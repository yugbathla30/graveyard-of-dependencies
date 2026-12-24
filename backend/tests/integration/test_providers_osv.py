from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from app.domain import Vulnerability
from app.services.providers.base import ProviderError
from app.services.providers.http import HttpClient
from app.services.providers.osv import OsvProvider

FIX = Path(__file__).resolve().parents[1] / "fixtures"
BATCH = "https://api.osv.dev/v1/querybatch"


async def _noop(_s):
    return None


@pytest.fixture
async def osv():
    http = HttpClient(sleep=_noop)
    yield OsvProvider(http)
    await http.aclose()


def vuln_doc(vid, pkg="example-lib", eco="npm", sev="HIGH", fixed="1.2.3"):
    return {"id": vid, "summary": f"summary {vid}", "aliases": [f"CVE-for-{vid}"], "database_specific": {"severity": sev},
            "affected": [{"package": {"ecosystem": eco, "name": pkg},
                          "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": fixed}]}]}]}


@respx.mock
async def test_query_maps_results_and_extracts(osv):
    respx.post(BATCH).respond(200, json={"results": [{"vulns": [{"id": "GHSA-a"}]}, {}]})
    respx.get("https://api.osv.dev/v1/vulns/GHSA-a").respond(200, json=vuln_doc("GHSA-a"))
    out = await osv.query([("npm", "example-lib", "1.0.0"), ("pypi", "clean", "2.0")])
    v = out[("npm", "example-lib", "1.0.0")][0]
    assert isinstance(v, Vulnerability) and v.id == "GHSA-a" and v.severity == "high" and v.fixed_in == "1.2.3"
    assert out[("pypi", "clean", "2.0")] == []


@respx.mock
async def test_ecosystem_names_in_payload(osv):
    route = respx.post(BATCH).respond(200, json={"results": [{}, {}]})
    await osv.query([("npm", "a", "1.0.0"), ("pypi", "b", "2.0")])
    q = json.loads(route.calls[0].request.content)["queries"]
    assert q == [{"package": {"name": "a", "ecosystem": "npm"}, "version": "1.0.0"},
                 {"package": {"name": "b", "ecosystem": "PyPI"}, "version": "2.0"}]


@respx.mock
async def test_items_without_version_are_skipped(osv):
    route = respx.post(BATCH).respond(200, json={"results": [{}]})
    out = await osv.query([("npm", "a", None), ("npm", "b", "1.0.0"), ("npm", "c", "")])
    assert list(out) == [("npm", "b", "1.0.0")]
    assert len(json.loads(route.calls[0].request.content)["queries"]) == 1
    assert await osv.query([("npm", "a", None)]) == {} and route.call_count == 1  # nothing to ask => no request


@respx.mock
async def test_chunks_of_500(osv):
    route = respx.post(BATCH).mock(side_effect=lambda req: httpx.Response(
        200, json={"results": [{} for _ in json.loads(req.content)["queries"]]}))
    items = [("npm", f"p{i}", "1.0.0") for i in range(1201)]
    out = await osv.query(items)
    assert [len(json.loads(c.request.content)["queries"]) for c in route.calls] == [500, 500, 201]
    assert len(out) == 1201


@respx.mock
async def test_detail_requests_are_deduped(osv):
    respx.post(BATCH).respond(200, json={"results": [{"vulns": [{"id": "GHSA-shared"}, {"id": "GHSA-own"}]},
                                                     {"vulns": [{"id": "GHSA-shared"}]}]})
    shared = respx.get("https://api.osv.dev/v1/vulns/GHSA-shared").respond(200, json=vuln_doc("GHSA-shared", "a"))
    own = respx.get("https://api.osv.dev/v1/vulns/GHSA-own").respond(200, json=vuln_doc("GHSA-own", "a"))
    out = await osv.query([("npm", "a", "1.0.0"), ("npm", "b", "1.0.0")])
    assert shared.call_count == 1 and own.call_count == 1
    assert [v.id for v in out[("npm", "a", "1.0.0")]] == ["GHSA-shared", "GHSA-own"]
    assert [v.id for v in out[("npm", "b", "1.0.0")]] == ["GHSA-shared"]


@respx.mock
async def test_detail_lru_cache_across_queries(osv):
    respx.post(BATCH).respond(200, json={"results": [{"vulns": [{"id": "GHSA-a"}]}]})
    detail = respx.get("https://api.osv.dev/v1/vulns/GHSA-a").respond(200, json=vuln_doc("GHSA-a"))
    await osv.query([("npm", "example-lib", "1.0.0")])
    await osv.query([("npm", "example-lib", "1.0.0")])
    assert detail.call_count == 1


@respx.mock
async def test_lru_is_bounded(osv):
    calls = {"n": 0}

    def batch(req):
        n = calls["n"]
        calls["n"] += 1
        return httpx.Response(200, json={"results": [{"vulns": [{"id": f"V-{n}-{i}"} for i in range(700)]}]})

    respx.post(BATCH).mock(side_effect=batch)
    respx.get(url__regex=r"https://api\.osv\.dev/v1/vulns/.*").mock(
        side_effect=lambda req: httpx.Response(200, json=vuln_doc(req.url.path.rsplit("/", 1)[-1])))
    for _ in range(4):  # 2800 distinct ids
        await osv.query([("npm", "example-lib", "1.0.0")])
    assert len(osv._cache) == 2000


@respx.mock
async def test_provider_down_raises(osv):
    respx.post(BATCH).respond(503)
    with pytest.raises(ProviderError):
        await osv.query([("npm", "a", "1.0.0")])


@respx.mock
async def test_malformed_batch_response_raises(osv):
    respx.post(BATCH).respond(200, json={"results": []})
    with pytest.raises(ProviderError):
        await osv.query([("npm", "a", "1.0.0")])


@respx.mock
async def test_detail_failure_keeps_finding_with_unknown_severity(osv):
    respx.post(BATCH).respond(200, json={"results": [{"vulns": [{"id": "GHSA-x"}]}]})
    respx.get("https://api.osv.dev/v1/vulns/GHSA-x").respond(500)
    out = await osv.query([("npm", "a", "1.0.0")])
    v = out[("npm", "a", "1.0.0")][0]
    assert v.id == "GHSA-x" and v.severity == "unknown" and v.fixed_in is None
    assert v.url == "https://osv.dev/vulnerability/GHSA-x"


@respx.mock
async def test_real_fixture_roundtrip(osv):
    doc = json.loads((FIX / "osv_vuln.json").read_text())
    respx.post(BATCH).respond(200, json={"results": [{"vulns": [{"id": doc["id"]}]}]})
    respx.get(f"https://api.osv.dev/v1/vulns/{doc['id']}").respond(200, json=doc)
    out = await osv.query([("npm", "example-lib", "2.0.0")])
    v = out[("npm", "example-lib", "2.0.0")][0]
    assert v.severity == "high" and v.fixed_in
