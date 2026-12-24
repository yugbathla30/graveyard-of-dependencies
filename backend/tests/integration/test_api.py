from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.db.models import AlternativeCache, Notification, Package, Project, ProjectDependency, Scan
from app.db.session import session_scope
from app.domain import Vulnerability
from app.main import create_app
from app.services.providers.base import NotFound, ProviderError

from .fakes import FakeGithub, FakeNpm, FakeOsv, FakePypi, NOW, healthy_repo, make_providers, npm_doc, pypi_doc, standard_providers

API = "/api/v1"
UPLOAD = {"package.json": '{"dependencies": {"left-pad": "^1.0.0", "lodash": "^4.0.0"}, "devDependencies": {"jest": "^29.0.0"}}',
          "requirements.txt": "requests==2.31.0\nflask>=2.0\n"}


def mk_app(settings, providers=None, manual=False):
    app = create_app(settings, providers or standard_providers(), start_background=False)
    if manual:  # keep submitted scans queued
        app.state.runner.submit = lambda sid: True
    return app


@pytest.fixture
def app(settings):
    a = mk_app(settings)
    yield a
    a.state.engine.dispose()


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


def multipart(files: dict, **form):
    return {"files": [("files", (n, c.encode(), "text/plain")) for n, c in files.items()], "data": form}


async def submit_upload(client, app, files=None, name="demo", wait=True):
    r = await client.post(f"{API}/projects/scan", files=[("files", (n, c.encode(), "text/plain")) for n, c in (files or UPLOAD).items()],
                          data={"name": name})
    assert r.status_code == 202, r.text
    if wait:
        await app.state.runner.wait_idle(10)
    return r.json()


@pytest.fixture
async def scanned(client, app):
    acc = await submit_upload(client, app)
    return acc


# ================================================================= basics
async def test_health(client):
    r = await client.get(f"{API}/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["db"] == "ok" and body["osv_enabled"] is True
    assert body["github_token"] is True and body["version"]
    assert r.headers["x-content-type-options"] == "nosniff"


async def test_health_without_github_token(settings):
    prov = standard_providers()
    prov.github.has_token = False
    app = mk_app(settings, prov)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get(f"{API}/health")).json()["github_token"] is False


async def test_auth_required_when_token_configured(settings):
    settings.api_token = "s3cret-token"
    app = mk_app(settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get(f"{API}/health")).status_code == 200  # public
        for path in ("/projects", "/overview", "/packages", "/notifications", "/scans/1", "/projects/1/health"):
            r = await c.get(API + path)
            assert r.status_code == 401 and r.json() == {"detail": "Missing or invalid API token."}, path
        assert (await c.post(f"{API}/projects/scan", json={"repo_url": "o/r"})).status_code == 401
        assert (await c.delete(f"{API}/projects/1")).status_code == 401
        bad = {"Authorization": "Bearer nope"}
        assert (await c.get(f"{API}/projects", headers=bad)).status_code == 401
        assert (await c.get(f"{API}/projects", headers={"Authorization": "Basic s3cret-token"})).status_code == 401
        ok = {"Authorization": "Bearer s3cret-token"}
        assert (await c.get(f"{API}/projects", headers=ok)).status_code == 200
        assert (await c.get(f"{API}/overview", headers=ok)).status_code == 200


async def test_no_auth_needed_without_token(client):
    assert (await client.get(f"{API}/projects")).status_code == 200


async def test_unknown_api_paths_return_json_404(client):
    for path in ("/api/nope", "/api/v1/nope", "/api/v1/projects/1/nope"):
        r = await client.get(path)
        assert r.status_code == 404 and isinstance(r.json()["detail"], str), path
        assert r.headers["content-type"].startswith("application/json")
    r = await client.post("/api/whatever")
    assert r.status_code in (404, 405) and "detail" in r.json()


async def test_method_not_allowed_is_json(client):
    r = await client.delete(f"{API}/health")
    assert r.status_code == 405 and isinstance(r.json()["detail"], str)


async def test_validation_errors_have_string_detail(client):
    r = await client.get(f"{API}/projects/abc")
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)


async def test_gzip_for_large_responses(client, app):
    await submit_upload(client, app)
    r = await client.get(f"{API}/projects/1/dependencies", params={"page_size": 200}, headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers.get("content-encoding") == "gzip"


# ================================================================= scan submission
async def test_scan_github_url_accepted(client, app):
    app.state.runner.submit = lambda sid: True
    r = await client.post(f"{API}/projects/scan", json={"repo_url": "https://github.com/Owner/Repo", "name": "Mine"})
    assert r.status_code == 202
    body = r.json()
    assert set(body) == {"scan_id", "project_id", "status"} and body["status"] == "queued"
    p = (await client.get(f"{API}/projects/{body['project_id']}")).json()
    assert p["name"] == "Mine" and p["source_type"] == "github" and p["source_ref"] == "https://github.com/owner/repo"
    assert p["last_scan"]["status"] == "queued" and p["last_scan"]["id"] == body["scan_id"]
    assert p["monitor_enabled"] is False and p["summary"]["total"] == 0 and p["summary"]["overall_dvi"] is None
    assert set(p["summary"]["counts"]) == {"healthy", "stable", "at_risk", "critical", "dormant", "insufficient_data"}


async def test_same_repo_same_project_and_active_scan_reused(client, app):
    app.state.runner.submit = lambda sid: True
    a = (await client.post(f"{API}/projects/scan", json={"repo_url": "https://github.com/o/r"})).json()
    b = (await client.post(f"{API}/projects/scan", json={"repo_url": "github.com/O/R.git"})).json()
    assert a["project_id"] == b["project_id"] and a["scan_id"] == b["scan_id"]
    c = (await client.post(f"{API}/projects/scan", json={"repo_url": "o/other"})).json()
    assert c["project_id"] != a["project_id"]
    assert len((await client.get(f"{API}/projects")).json()["items"]) == 2


async def test_second_scan_after_first_finishes_is_new(client, app):
    a = (await client.post(f"{API}/projects/scan", json={"repo_url": "o/r"})).json()
    await app.state.runner.wait_idle(5)
    b = (await client.post(f"{API}/projects/scan", json={"repo_url": "o/r"})).json()
    assert a["project_id"] == b["project_id"] and a["scan_id"] != b["scan_id"]


@pytest.mark.parametrize("url", ["https://gitlab.com/o/r", "https://github.com.evil.com/o/r", "file:///etc/passwd",
                                 "https://u:p@github.com/o/r", "https://github.com/onlyowner", "javascript:alert(1)",
                                 "https://github.com:8080/o/r", "x" * 3000])
async def test_scan_invalid_url_400(client, url):
    r = await client.post(f"{API}/projects/scan", json={"repo_url": url})
    assert r.status_code == 400 and isinstance(r.json()["detail"], str)
    assert (await client.get(f"{API}/projects")).json()["items"] == []


@pytest.mark.parametrize("body", [{}, {"repo_url": ""}, {"repo_url": 5}, [], "x", {"repo_url": "o/r", "name": 5}])
async def test_scan_json_validation_422(client, body):
    r = await client.post(f"{API}/projects/scan", json=body)
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)


async def test_scan_nothing_given_422(client):
    assert (await client.post(f"{API}/projects/scan")).status_code == 422
    assert (await client.post(f"{API}/projects/scan", content=b"x", headers={"content-type": "application/json"})).status_code == 422
    assert (await client.post(f"{API}/projects/scan", data={"name": "only a name"})).status_code == 422
    assert (await client.post(f"{API}/projects/scan", content=b"hello", headers={"content-type": "text/plain"})).status_code == 422


async def test_upload_ok_and_scan_runs(client, app):
    acc = await submit_upload(client, app, name="My upload")
    p = (await client.get(f"{API}/projects/{acc['project_id']}")).json()
    assert p["name"] == "My upload" and p["source_type"] == "upload" and p["source_ref"].startswith("upload:")
    assert p["last_scan"]["status"] == "completed"
    assert p["summary"]["total"] >= 5 and p["summary"]["overall_dvi"] is not None


async def test_upload_default_name_and_files_bracket_field(client, app):
    r = await client.post(f"{API}/projects/scan", files=[("files[]", ("requirements.txt", b"requests==2.31.0\n", "text/plain"))])
    assert r.status_code == 202
    await app.state.runner.wait_idle(5)
    assert (await client.get(f"{API}/projects/{r.json()['project_id']}")).json()["name"] == "requirements.txt"


async def test_upload_unsupported_filename_415(client):
    for name in ("Pipfile.lock", "malware.exe", "notes.txt", "../../etc/passwd"):
        r = await client.post(f"{API}/projects/scan", files=[("files", (name, b"{}", "text/plain"))])
        assert r.status_code == 415, name
    assert (await client.get(f"{API}/projects")).json()["items"] == []


async def test_upload_path_in_filename_is_stripped(client, app):
    r = await client.post(f"{API}/projects/scan", files=[("files", ("some/dir/package.json", b'{"dependencies": {"lodash": "^4"}}', "text/plain"))])
    assert r.status_code == 202
    with session_scope(app.state.session_factory) as s:
        assert s.scalars(select(Scan)).first().input["files"][0]["path"] == "package.json"


async def test_upload_too_many_files_413(client, settings):
    files = [("files", (f"requirements-{i}.txt", b"requests\n", "text/plain")) for i in range(settings.max_files + 1)]
    assert (await client.post(f"{API}/projects/scan", files=files)).status_code == 413


async def test_upload_too_large_413(client, settings):
    big = b'{"dependencies": {}, "x": "' + b"a" * (settings.max_upload_bytes + 10) + b'"}'
    r = await client.post(f"{API}/projects/scan", files=[("files", ("package.json", big, "text/plain"))])
    assert r.status_code == 413


async def test_upload_not_utf8_400(client):
    r = await client.post(f"{API}/projects/scan", files=[("files", ("requirements.txt", b"\xff\xfe\x00bad", "text/plain"))])
    assert r.status_code == 400


async def test_upload_all_unparsable_400_but_partial_ok(client, app):
    r = await client.post(f"{API}/projects/scan", files=[("files", ("package.json", b"{broken", "text/plain"))])
    assert r.status_code == 400 and "package.json" in r.json()["detail"]
    r = await client.post(f"{API}/projects/scan", files=[("files", ("package.json", b"{broken", "text/plain")),
                                                       ("files", ("requirements.txt", b"requests\n", "text/plain"))])
    assert r.status_code == 202


async def test_rate_limit_on_scan_rescan_check(settings):
    settings.rate_limit_per_min = 3
    app = mk_app(settings, manual=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        codes = [(await c.post(f"{API}/projects/scan", json={"repo_url": f"o/r{i}"})).status_code for i in range(5)]
        assert codes == [202, 202, 202, 429, 429]
        r = await c.post(f"{API}/projects/scan", json={"repo_url": "o/x"})
        assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1 and "detail" in r.json()
        assert (await c.post(f"{API}/projects/1/rescan")).status_code == 429  # shared bucket per client
        assert (await c.post(f"{API}/packages/check", json={"ecosystem": "npm", "name": "lodash"})).status_code == 429
        assert (await c.get(f"{API}/projects")).status_code == 200  # reads are not limited


async def test_rate_limit_applies_after_validation_passes_only_to_bucket(settings):
    settings.rate_limit_per_min = 2
    app = mk_app(settings, manual=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        for _ in range(2):
            await c.post(f"{API}/projects/scan", json={"repo_url": "o/r"})
        assert (await c.post(f"{API}/projects/scan", json={"repo_url": "o/r"})).status_code == 429


# ================================================================= rescan / scans / projects
async def test_rescan_github_and_upload(client, app):
    acc = await submit_upload(client, app)
    r = await client.post(f"{API}/projects/{acc['project_id']}/rescan")
    assert r.status_code == 202 and r.json()["project_id"] == acc["project_id"] and r.json()["scan_id"] != acc["scan_id"]
    await app.state.runner.wait_idle(10)
    with session_scope(app.state.session_factory) as s:
        scans = s.scalars(select(Scan).where(Scan.project_id == acc["project_id"]).order_by(Scan.id)).all()
        assert scans[0].input is None and [f["path"] for f in scans[1].input["files"]] and scans[1].status == "completed"


async def test_rescan_404(client):
    assert (await client.post(f"{API}/projects/999/rescan")).status_code == 404


async def test_get_scan(client, app):
    acc = await submit_upload(client, app)
    r = await client.get(f"{API}/scans/{acc['scan_id']}")
    assert r.status_code == 200
    s = r.json()
    assert s["id"] == acc["scan_id"] and s["status"] == "completed" and s["stage"] == "reporting"
    assert s["stages"] == ["validating", "discovering", "parsing", "resolving", "collecting", "vulnerabilities", "scoring", "reporting"]
    assert s["progress"]["done"] == s["progress"]["total"] > 0
    assert s["finished_at"] and s["started_at"] and s["created_at"] and s["error"] is None
    assert isinstance(s["warnings"], list) and {m["path"] for m in s["manifests"]} == {"package.json", "requirements.txt"}
    assert (await client.get(f"{API}/scans/999")).status_code == 404


async def test_failed_scan_exposes_safe_error(client, app):
    r = await client.post(f"{API}/projects/scan", json={"repo_url": "o/private"})
    await app.state.runner.wait_idle(5)
    s = (await client.get(f"{API}/scans/{r.json()['scan_id']}")).json()
    assert s["status"] == "failed" and "private" in s["error"].lower()


async def test_projects_list_newest_first_and_detail(client, app):
    a = await submit_upload(client, app, name="first")
    b = await submit_upload(client, app, name="second")
    items = (await client.get(f"{API}/projects")).json()["items"]
    assert [i["id"] for i in items] == [b["project_id"], a["project_id"]]
    await client.post(f"{API}/projects/{a['project_id']}/rescan")
    await app.state.runner.wait_idle(10)
    d = (await client.get(f"{API}/projects/{a['project_id']}")).json()
    assert len(d["scans"]) == 2 and d["scans"][0]["id"] > d["scans"][1]["id"]
    assert (await client.get(f"{API}/projects/999")).status_code == 404


async def test_delete_project_cascades_and_keeps_packages(client, app):
    acc = await submit_upload(client, app)
    with session_scope(app.state.session_factory) as s:
        npkg = len(s.scalars(select(Package)).all())
        s.add(Notification(project_id=acc["project_id"], kind="x", message="m"))
    assert (await client.delete(f"{API}/projects/{acc['project_id']}")).status_code == 204
    assert (await client.get(f"{API}/projects/{acc['project_id']}")).status_code == 404
    assert (await client.get(f"{API}/scans/{acc['scan_id']}")).status_code == 404
    with session_scope(app.state.session_factory) as s:
        assert len(s.scalars(select(Package)).all()) == npkg > 0
        assert s.scalars(select(ProjectDependency)).all() == [] and s.scalars(select(Notification)).all() == []
    assert (await client.delete(f"{API}/projects/{acc['project_id']}")).status_code == 404


# ================================================================= health
async def test_health_409_before_completed_scan(settings):
    app = mk_app(settings, manual=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        pid = (await c.post(f"{API}/projects/scan", json={"repo_url": "o/r"})).json()["project_id"]
        for path in ("health", "report"):
            r = await c.get(f"{API}/projects/{pid}/{path}")
            assert r.status_code == 409 and isinstance(r.json()["detail"], str)
        assert (await c.get(f"{API}/projects/999/health")).status_code == 404
        deps = await c.get(f"{API}/projects/{pid}/dependencies")
        assert deps.status_code == 200 and deps.json() == {"items": [], "total": 0, "page": 1, "page_size": 50}
        g = (await c.get(f"{API}/projects/{pid}/graph")).json()
        assert [n["id"] for n in g["nodes"]] == ["root"] and g["edges"] == []


async def test_project_health(client, app, scanned):
    r = await client.get(f"{API}/projects/{scanned['project_id']}/health")
    assert r.status_code == 200
    h = r.json()
    assert h["project_id"] == scanned["project_id"] and h["scan_id"] == scanned["scan_id"]
    assert isinstance(h["overall_dvi"], int) and h["classification"] in ("healthy", "stable", "at_risk", "critical", "dormant")
    assert h["direct"] == 5 and h["transitive"] >= 4 and h["total"] == h["direct"] + h["transitive"]
    assert sum(h["counts"].values()) == h["total"]
    assert h["vulnerable"] == 0 and h["deprecated"] == 0 and h["archived"] == 0
    assert 0 < h["confidence_avg"] <= 100
    assert set(h["coverage"]) == {"registry", "repository", "vulnerabilities_checked"}
    assert h["coverage"]["registry"] == h["total"] and h["coverage"]["vulnerabilities_checked"] == h["total"]
    assert all(isinstance(v, int) for v in h["coverage"].values())
    assert 1 <= len(h["top_risks"]) <= 5 and all(t["direct"] for t in h["top_risks"])
    assert [t["dvi"] for t in h["top_risks"]] == sorted(t["dvi"] for t in h["top_risks"])
    assert h["history"][-1]["scan_id"] == scanned["scan_id"] and h["history"][-1]["overall_dvi"] == h["overall_dvi"]


async def test_project_health_reflects_vulns_and_deprecation(settings):
    prov = standard_providers()
    prov.osv.vulns[("npm", "lodash")] = [Vulnerability(id="GHSA-1", severity="critical")]
    prov.npm.docs["left-pad"] = npm_doc("left-pad", {"1.3.0": {}}, repo="stevemao/left-pad", deprecated="use padStart")
    prov.github.repos[("lodash", "lodash")] = {**healthy_repo(), "repo_status": "archived"}
    app = mk_app(settings, prov)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        acc = await submit_upload(c, app)
        h = (await c.get(f"{API}/projects/{acc['project_id']}/health")).json()
        assert h["vulnerable"] == 1 and h["deprecated"] == 1 and h["archived"] == 1
        top = [t["name"] for t in h["top_risks"]]
        assert top[0] in ("left-pad", "lodash")


# ================================================================= dependencies
async def deps(client, pid, **params):
    r = await client.get(f"{API}/projects/{pid}/dependencies", params=params)
    return r


async def test_dependencies_default_listing_and_row_shape(client, scanned):
    r = await deps(client, scanned["project_id"])
    assert r.status_code == 200
    body = r.json()
    assert body["page"] == 1 and body["page_size"] == 50 and body["total"] == len(body["items"]) >= 9
    row = next(i for i in body["items"] if i["name"] == "lodash")
    assert set(row) == {"package_id", "name", "ecosystem", "constraint", "resolved_version", "latest_version", "outdated",
                        "dvi", "classification", "confidence", "deterioration_level", "last_release", "last_commit",
                        "vuln_count", "deprecated", "archived", "direct", "depth", "blast_radius", "dep_type",
                        "source_files", "skipped_reason", "locked"}
    assert row["locked"] is False  # nothing but the constraint was known
    assert row["constraint"] == "^4.0.0" and row["resolved_version"] == "4.17.21" and row["latest_version"] == "4.17.21"
    assert row["outdated"] is False and row["direct"] is True and row["depth"] == 1 and row["blast_radius"] == 1
    assert row["dep_type"] == "prod" and row["source_files"] == ["package.json"] and row["skipped_reason"] is None
    assert row["last_release"] and row["last_commit"] and row["vuln_count"] == 0
    lp = next(i for i in body["items"] if i["name"] == "left-pad")
    assert lp["resolved_version"] == "1.3.0"


async def test_dependencies_sorting(client, scanned):
    pid = scanned["project_id"]
    def names(r): return [i["name"] for i in r.json()["items"]]
    asc = (await deps(client, pid, sort="dvi")).json()["items"]
    vals = [i["dvi"] for i in asc if i["dvi"] is not None]
    assert vals == sorted(vals)
    desc = (await deps(client, pid, sort="-dvi")).json()["items"]
    vals = [i["dvi"] for i in desc if i["dvi"] is not None]
    assert vals == sorted(vals, reverse=True)
    assert names(await deps(client, pid, sort="name")) == sorted(names(await deps(client, pid, sort="name")), key=str.lower)
    assert names(await deps(client, pid, sort="-name")) == sorted(names(await deps(client, pid, sort="name")), key=str.lower, reverse=True)
    br = (await deps(client, pid, sort="-blast_radius")).json()["items"]
    assert br[0]["name"] in ("two", "urllib3", "certifi", "werkzeug", "one") or br[0]["blast_radius"] == max(i["blast_radius"] for i in br)
    assert [i["blast_radius"] for i in br] == sorted((i["blast_radius"] for i in br), reverse=True)
    for s in ("last_release", "-last_release", "confidence", "-confidence", "blast_radius"):
        assert (await deps(client, pid, sort=s)).status_code == 200


async def test_dependencies_nulls_sort_last(settings):
    files = {"package.json": '{"dependencies": {"lodash": "^4", "gitdep": "github:a/b", "ghost": "1"}}'}
    app = mk_app(settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        acc = await submit_upload(c, app, files)
        for s in ("dvi", "-dvi"):
            items = (await c.get(f"{API}/projects/{acc['project_id']}/dependencies", params={"sort": s})).json()["items"]
            assert items[0]["name"] == "lodash" and items[-1]["dvi"] is None and items[-2]["dvi"] is None
        skipped = [i for i in items if i["skipped_reason"]]
        assert skipped[0]["name"] == "gitdep" and skipped[0]["package_id"] is None and skipped[0]["classification"] is None


async def test_dependencies_filters(client, scanned):
    pid = scanned["project_id"]
    r = (await deps(client, pid, q="LOD")).json()
    assert [i["name"] for i in r["items"]] == ["lodash"] and r["total"] == 1
    assert {i["ecosystem"] for i in (await deps(client, pid, ecosystem="pypi")).json()["items"]} == {"pypi"}
    d = (await deps(client, pid, direct="true")).json()
    assert d["total"] == 5 and all(i["direct"] for i in d["items"])
    t = (await deps(client, pid, direct="false")).json()
    assert t["total"] >= 4 and not any(i["direct"] for i in t["items"])
    assert [i["name"] for i in (await deps(client, pid, dep_type="dev")).json()["items"]] == ["jest"]
    cls = (await deps(client, pid)).json()["items"][0]["classification"]
    got = (await deps(client, pid, classification=cls)).json()
    assert got["total"] >= 1 and {i["classification"] for i in got["items"]} == {cls}
    assert (await deps(client, pid, q="zzzz-none")).json() == {"items": [], "total": 0, "page": 1, "page_size": 50}


async def test_dependencies_pagination(client, scanned):
    pid = scanned["project_id"]
    full = (await deps(client, pid, sort="name", page_size=200)).json()
    p1 = (await deps(client, pid, sort="name", page_size=4, page=1)).json()
    p2 = (await deps(client, pid, sort="name", page_size=4, page=2)).json()
    p9 = (await deps(client, pid, sort="name", page_size=4, page=99)).json()
    assert p1["items"] + p2["items"] == full["items"][:8] and p1["total"] == full["total"]
    assert p9["items"] == [] and p9["page"] == 99 and p9["total"] == full["total"]


@pytest.mark.parametrize("params", [{"page": 0}, {"page": -1}, {"page_size": 0}, {"page_size": 201}, {"page": "x"},
                                    {"sort": "bogus"}, {"sort": "dvi; drop"}, {"classification": "nope"},
                                    {"ecosystem": "cargo"}, {"dep_type": "x"}, {"direct": "maybe"}])
async def test_dependencies_bad_params_422(client, scanned, params):
    r = await deps(client, scanned["project_id"], **params)
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)


async def test_dependencies_page_size_bounds_ok(client, scanned):
    assert (await deps(client, scanned["project_id"], page_size=1)).json()["items"].__len__() == 1
    assert (await deps(client, scanned["project_id"], page_size=200)).status_code == 200
    assert (await client.get(f"{API}/projects/999/dependencies")).status_code == 404


# ================================================================= graph
def node_pid_ok(g):
    return all(isinstance(n["package_id"], int) for n in g["nodes"] if n["id"] != "root")


async def test_graph(client, scanned):
    g = (await client.get(f"{API}/projects/{scanned['project_id']}/graph")).json()
    ids = {n["id"] for n in g["nodes"]}
    assert g["nodes"][0]["package_id"] is None and node_pid_ok(g)
    assert "root" in ids and g["truncated"] is False and g["depth_limit"] >= 1
    node = next(n for n in g["nodes"] if n["label"] == "lodash")
    assert set(node) == {"id", "package_id", "label", "ecosystem", "classification", "dvi", "direct", "depth", "blast_radius",
                         "resolved_version"}
    assert all(e["source"] in ids and e["target"] in ids for e in g["edges"])
    assert sum(1 for e in g["edges"] if e["source"] == "root") == 5
    labels = {n["label"] for n in g["nodes"]}
    assert {"one", "two", "urllib3"} <= labels
    one, two = (next(n["id"] for n in g["nodes"] if n["label"] == x) for x in ("one", "two"))
    assert {"source": one, "target": two} in g["edges"]


async def test_graph_max_nodes_truncates(client, scanned):
    g = (await client.get(f"{API}/projects/{scanned['project_id']}/graph", params={"max_nodes": 3})).json()
    assert g["truncated"] is True and len(g["nodes"]) == 4  # root + 3
    ids = {n["id"] for n in g["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in g["edges"])
    for bad in (0, 1001, "x"):
        assert (await client.get(f"{API}/projects/{scanned['project_id']}/graph", params={"max_nodes": bad})).status_code == 422


async def test_graph_classification_filter_keeps_ancestors(settings):
    prov = standard_providers()
    prov.github.repos[("acme", "two")] = {**healthy_repo(), "repo_status": "archived"}
    app = mk_app(settings, prov)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        acc = await submit_upload(c, app)
        g = (await c.get(f"{API}/projects/{acc['project_id']}/graph", params={"classification": "critical"})).json()
        labels = {n["label"] for n in g["nodes"]}
        assert labels == {"root", "two", "one", "left-pad"}  # matching node + its ancestors
        assert (await c.get(f"{API}/projects/{acc['project_id']}/graph", params={"classification": "bogus"})).status_code == 422


# ================================================================= report
async def test_report_markdown_and_json(client, scanned):
    pid = scanned["project_id"]
    r = await client.get(f"{API}/projects/{pid}/report")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment;") and re.search(r'filename="graveyard-demo-\d{8}\.md"', cd)
    assert "# Dependency health report: demo" in r.text and "lodash" in r.text and "| Package |" in r.text
    j = await client.get(f"{API}/projects/{pid}/report", params={"format": "json"})
    assert j.status_code == 200 and j.headers["content-type"].startswith("application/json")
    assert re.search(r'filename="graveyard-demo-\d{8}\.json"', j.headers["content-disposition"])
    body = j.json()
    assert body["project"]["name"] == "demo" and body["health"]["overall_dvi"] is not None
    assert any(d["name"] == "lodash" for d in body["dependencies"]) and body["notes"]
    assert (await client.get(f"{API}/projects/{pid}/report", params={"format": "pdf"})).status_code == 422
    assert (await client.get(f"{API}/projects/999/report")).status_code == 404


async def test_report_filename_is_sanitised(client, app):
    acc = await submit_upload(client, app, name='../../evil "name"\r\nX: y')
    r = await client.get(f"{API}/projects/{acc['project_id']}/report")
    cd = r.headers["content-disposition"]
    assert "\n" not in cd and "\r" not in cd and ".." not in cd and cd.count('"') == 2


# ================================================================= monitor
async def test_monitor_enable_disable(client, scanned):
    pid = scanned["project_id"]
    r = await client.post(f"{API}/projects/{pid}/monitor")
    assert r.status_code == 200
    body = r.json()
    assert body["monitor_enabled"] is True and body["interval_hours"] == 24
    nxt = datetime.fromisoformat(body["next_run_at"])
    assert abs((nxt - datetime.now(timezone.utc) - timedelta(hours=24)).total_seconds()) < 120
    r = await client.post(f"{API}/projects/{pid}/monitor", json={"interval_hours": 6})
    assert r.json()["interval_hours"] == 6
    p = (await client.get(f"{API}/projects/{pid}")).json()
    assert p["monitor_enabled"] is True and p["monitor_interval_hours"] == 6 and p["next_monitor_at"]
    r = await client.delete(f"{API}/projects/{pid}/monitor")
    assert r.status_code == 200 and r.json() == {"monitor_enabled": False}
    p = (await client.get(f"{API}/projects/{pid}")).json()
    assert p["monitor_enabled"] is False and p["next_monitor_at"] is None


@pytest.mark.parametrize("body", [{"interval_hours": 0}, {"interval_hours": 169}, {"interval_hours": "x"}, {"interval_hours": -5}])
async def test_monitor_validation(client, scanned, body):
    r = await client.post(f"{API}/projects/{scanned['project_id']}/monitor", json=body)
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)


async def test_monitor_bounds_and_404(client, scanned):
    pid = scanned["project_id"]
    assert (await client.post(f"{API}/projects/{pid}/monitor", json={"interval_hours": 1})).status_code == 200
    assert (await client.post(f"{API}/projects/{pid}/monitor", json={"interval_hours": 168})).status_code == 200
    assert (await client.post(f"{API}/projects/999/monitor")).status_code == 404
    assert (await client.delete(f"{API}/projects/999/monitor")).status_code == 404


# ================================================================= packages
async def test_package_detail_history_and_used_by(client, app, scanned):
    lp = (await client.get(f"{API}/packages", params={"q": "lodash"})).json()["items"][0]
    r = await client.get(f"{API}/packages/{lp['id']}")
    assert r.status_code == 200
    d = r.json()
    assert d["name"] == "lodash" and d["ecosystem"] == "npm" and d["latest_version"] == "4.17.21"
    assert d["registry_url"] == "https://www.npmjs.com/package/lodash" and d["repo_url"] == "https://github.com/lodash/lodash"
    assert d["license"] == "MIT" and d["description"]
    assert d["health"]["dvi"] == lp["dvi"] and d["health"]["components"] and "deterioration" in d["health"]
    assert "now" not in d["signals"] and "_registry" not in d["signals"] and d["signals"]["vulns_checked"] is True
    assert d["vulnerabilities"] == [] and d["fetched_at"]
    assert d["assessed_version"] == "4.17.21"
    assert d["used_by"] == [{"project_id": scanned["project_id"], "name": "demo", "resolved_version": "4.17.21", "dvi": lp["dvi"]}]
    h = (await client.get(f"{API}/packages/{lp['id']}/history")).json()["items"]
    assert len(h) == 1 and set(h[0]) == {"observed_at", "dvi", "classification", "confidence", "deterioration_level", "model_version"}
    assert (await client.get(f"{API}/packages/999")).status_code == 404
    assert (await client.get(f"{API}/packages/999/history")).status_code == 404
    assert (await client.get(f"{API}/packages/999/alternatives")).status_code == 404


async def test_used_by_ignores_deleted_projects(client, app, scanned):
    pid = (await client.get(f"{API}/packages", params={"q": "lodash"})).json()["items"][0]["id"]
    await client.delete(f"{API}/projects/{scanned['project_id']}")
    assert (await client.get(f"{API}/packages/{pid}")).json()["used_by"] == []


async def test_leaderboard_filters_sort_pagination(client, app, scanned):
    allp = (await client.get(f"{API}/packages", params={"page_size": 200})).json()
    assert allp["total"] == len(allp["items"]) >= 9 and allp["page"] == 1
    row = allp["items"][0]
    assert set(row) == {"id", "name", "ecosystem", "latest_version", "dvi", "classification", "confidence",
                        "deterioration_level", "deprecated", "archived", "last_release", "vuln_count", "fetched_at"}
    dv = [i["dvi"] for i in allp["items"]]
    assert dv == sorted(dv, reverse=True)  # default -dvi
    asc = (await client.get(f"{API}/packages", params={"sort": "dvi", "page_size": 200})).json()["items"]
    assert [i["dvi"] for i in asc] == sorted(dv)
    nm = [i["name"] for i in (await client.get(f"{API}/packages", params={"sort": "name", "page_size": 200})).json()["items"]]
    assert nm == sorted(nm, key=str.lower)
    assert (await client.get(f"{API}/packages", params={"sort": "last_release"})).status_code == 200
    py = (await client.get(f"{API}/packages", params={"ecosystem": "pypi"})).json()
    assert py["total"] == 5 and {i["ecosystem"] for i in py["items"]} == {"pypi"}
    assert (await client.get(f"{API}/packages", params={"q": "flas"})).json()["total"] == 1
    assert (await client.get(f"{API}/packages", params={"classification": row["classification"]})).json()["total"] >= 1
    assert (await client.get(f"{API}/packages", params={"deprecated": "true"})).json()["total"] == 0
    assert (await client.get(f"{API}/packages", params={"deprecated": "false"})).json()["total"] == allp["total"]
    p = (await client.get(f"{API}/packages", params={"page_size": 3, "page": 2, "sort": "name"})).json()
    assert len(p["items"]) == 3 and p["total"] == allp["total"]
    for bad in ({"page": 0}, {"page_size": 0}, {"page_size": 201}, {"sort": "bogus"}, {"classification": "x"}, {"ecosystem": "x"}):
        assert (await client.get(f"{API}/packages", params=bad)).status_code == 422, bad


async def test_leaderboard_deprecated_filter_and_percent_in_query(settings):
    prov = standard_providers()
    prov.npm.docs["left-pad"] = npm_doc("left-pad", {"1.3.0": {}}, repo="stevemao/left-pad", deprecated="use padStart")
    app = mk_app(settings, prov)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        await submit_upload(c, app)
        dep = (await c.get(f"{API}/packages", params={"deprecated": "true"})).json()
        assert [i["name"] for i in dep["items"]] == ["left-pad"] and dep["items"][0]["deprecated"] is True
        assert (await c.get(f"{API}/packages", params={"q": "%"})).json()["total"] == 0  # LIKE wildcards are escaped
        lr = (await c.get(f"{API}/packages", params={"sort": "-last_release", "page_size": 200})).json()["items"]
        dates = [i["last_release"] for i in lr if i["last_release"]]
        assert dates == sorted(dates, reverse=True)


async def test_package_check_npm_pypi_and_errors(client, app):
    r = await client.post(f"{API}/packages/check", json={"ecosystem": "npm", "name": "lodash"})
    assert r.status_code == 200
    d = r.json()
    assert d["name"] == "lodash" and d["health"]["dvi"] is not None and d["signals"]["vulns_checked"] is True
    assert d["used_by"] == []
    r = await client.post(f"{API}/packages/check", json={"ecosystem": "PyPI", "name": "Requests"})
    assert r.status_code == 200 and r.json()["ecosystem"] == "pypi" and r.json()["name"] == "Requests"
    assert (await client.get(f"{API}/packages/{d['id']}")).json()["health"]["dvi"] == d["health"]["dvi"]
    assert (await client.post(f"{API}/packages/check", json={"ecosystem": "npm", "name": "nope-nope"})).status_code == 404
    assert (await client.post(f"{API}/packages/check", json={"ecosystem": "cargo", "name": "x"})).status_code == 400
    for bad in ("../x", "a b", "", "x" * 300, "a/b/c", "evil;rm"):
        assert (await client.post(f"{API}/packages/check", json={"ecosystem": "npm", "name": bad})).status_code == 400, bad
    assert (await client.post(f"{API}/packages/check", json={"ecosystem": "npm"})).status_code == 422
    assert (await client.post(f"{API}/packages/check", json={})).status_code == 422


async def test_package_check_registry_down_is_502_without_leak(settings):
    prov = standard_providers()
    prov.npm.fail["lodash"] = ProviderError("https://registry.npmjs.org: HTTP 503 secret-internal")
    app = mk_app(settings, prov)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(f"{API}/packages/check", json={"ecosystem": "npm", "name": "lodash"})
        assert r.status_code == 502 and "secret" not in r.text


async def test_package_check_uses_cache(client, app):
    await client.post(f"{API}/packages/check", json={"ecosystem": "npm", "name": "lodash"})
    calls = len(app.state.providers.npm.calls)
    await client.post(f"{API}/packages/check", json={"ecosystem": "npm", "name": "lodash"})
    assert len(app.state.providers.npm.calls) == calls


async def test_package_check_timeout_504(settings, monkeypatch):
    from app.api.v1 import packages as pk
    monkeypatch.setattr(pk, "CHECK_TIMEOUT", 0.05)
    prov = standard_providers()
    prov.npm.delay = 1.0
    app = mk_app(settings, prov)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(f"{API}/packages/check", json={"ecosystem": "npm", "name": "lodash"})
        assert r.status_code == 504


async def test_alternatives_curated_and_cached(settings):
    prov = make_providers(npm=FakeNpm({
        "request": npm_doc("request", {"2.88.2": {}}, repo="request/request", deprecated="deprecated", description="Simple HTTP request client", keywords=["http", "client"]),
        "axios": npm_doc("axios", {"1.7.0": {}}, repo="axios/axios", description="Promise based HTTP client for the browser and node", keywords=["http", "client"]),
        "got": npm_doc("got", {"14.0.0": {}}, repo="sindresorhus/got", description="Human-friendly HTTP request library", keywords=["http", "client"]),
        "undici": npm_doc("undici", {"6.0.0": {}}, repo="nodejs/undici", description="HTTP/1.1 client", keywords=["http", "client"]),
    }))
    app = mk_app(settings, prov)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        acc = await submit_upload(c, app, {"package.json": '{"dependencies": {"request": "^2"}}'})
        pid = (await c.get(f"{API}/packages", params={"q": "request"})).json()["items"][0]["id"]
        r = await c.get(f"{API}/packages/{pid}/alternatives")
        assert r.status_code == 200
        body = r.json()
        names = [i["name"] for i in body["items"]]
        assert "axios" in names and "request" not in names
        item = body["items"][0]
        for k in ("name", "ecosystem", "similarity", "rank_score", "dvi", "curated", "evidence", "migration_note",
                  "package_id", "latest_version", "classification"):
            assert k in item
        assert item["curated"] is True and item["package_id"] and body["computed_at"] and "compatib" in body["note"].lower()
        calls = len(prov.npm.calls)
        r2 = await c.get(f"{API}/packages/{pid}/alternatives")
        assert r2.json() == body and len(prov.npm.calls) == calls  # served from cache
        with session_scope(app.state.session_factory) as s:
            row = s.scalar(select(AlternativeCache).where(AlternativeCache.package_id == pid))
            row.computed_at = row.computed_at - timedelta(hours=25)
        await c.get(f"{API}/packages/{pid}/alternatives")  # expired => recomputed (no error)


async def test_alternatives_empty_for_unknown_package(client, app, scanned):
    pid = (await client.get(f"{API}/packages", params={"q": "flask"})).json()["items"][0]["id"]
    r = await client.get(f"{API}/packages/{pid}/alternatives")
    assert r.status_code == 200 and r.json()["items"] == []


# ================================================================= notifications / overview
def _notify(app, project_id, n=3, read_first=False):
    with session_scope(app.state.session_factory) as s:
        for i in range(n):
            s.add(Notification(project_id=project_id, kind="deprecated", message=f"m{i}", read=(read_first and i == 0),
                               created_at=NOW + timedelta(minutes=i)))


async def test_notifications_list_read_and_read_all(client, app, scanned):
    _notify(app, scanned["project_id"], 3, read_first=True)
    allr = (await client.get(f"{API}/notifications")).json()["items"]
    assert [n["message"] for n in allr] == ["m2", "m1", "m0"]  # newest first
    assert set(allr[0]) == {"id", "project_id", "package_id", "kind", "message", "created_at", "read", "resolved_version"}
    assert [n["message"] for n in (await client.get(f"{API}/notifications", params={"unread": "true"})).json()["items"]] == ["m2", "m1"]
    assert [n["message"] for n in (await client.get(f"{API}/notifications", params={"unread": "false"})).json()["items"]] == ["m0"]
    assert (await client.get(f"{API}/notifications", params={"unread": "maybe"})).status_code == 422
    nid = allr[0]["id"]
    assert (await client.post(f"{API}/notifications/{nid}/read")).status_code == 204
    assert [n["message"] for n in (await client.get(f"{API}/notifications", params={"unread": "true"})).json()["items"]] == ["m1"]
    assert (await client.post(f"{API}/notifications/9999/read")).status_code == 404
    assert (await client.post(f"{API}/notifications/read-all")).status_code == 204
    assert (await client.get(f"{API}/notifications", params={"unread": "true"})).json()["items"] == []


async def test_notifications_capped_at_100(client, app, scanned):
    _notify(app, scanned["project_id"], 120)
    assert len((await client.get(f"{API}/notifications")).json()["items"]) == 100


async def test_overview_empty(client):
    r = await client.get(f"{API}/overview")
    assert r.status_code == 200
    assert r.json() == {"projects": 0, "packages": 0, "counts": {"healthy": 0, "stable": 0, "at_risk": 0, "critical": 0,
                                                                "dormant": 0, "insufficient_data": 0},
                        "avg_dvi": None, "recent_scans": [], "alerts": [], "trend": []}


async def test_overview_populated(client, app, scanned):
    _notify(app, scanned["project_id"], 7)
    o = (await client.get(f"{API}/overview")).json()
    assert o["projects"] == 1 and o["packages"] >= 9 and sum(o["counts"].values()) == o["packages"]
    assert 0 <= o["avg_dvi"] <= 100
    assert len(o["recent_scans"]) == 1 and o["recent_scans"][0]["status"] == "completed"
    assert len(o["alerts"]) == 5 and all(a["read"] is False for a in o["alerts"])
    assert o["trend"] and set(o["trend"][-1]) == {"date", "avg_dvi"} and re.match(r"\d{4}-\d{2}-\d{2}$", o["trend"][-1]["date"])


# ================================================================= static / SPA
@pytest.fixture
def spa_app(settings, tmp_path):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html>SPA</html>")
    (static / "assets" / "app.js").write_text("console.log(1)")
    (static / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("TOP SECRET")
    settings.static_dir = str(static)
    return mk_app(settings)


async def test_spa_fallback_and_assets(spa_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=spa_app), base_url="http://t") as c:
        r = await c.get("/")
        assert r.status_code == 200 and "SPA" in r.text
        for path in ("/projects/12", "/packages/3/anything", "/dashboard"):
            assert "SPA" in (await c.get(path)).text
        a = await c.get("/assets/app.js")
        assert a.status_code == 200 and a.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert (await c.get("/assets/missing.js")).status_code == 404
        assert (await c.get("/favicon.svg")).text == "<svg/>"
        n = await c.get("/api/v1/nope")
        assert n.status_code == 404 and n.headers["content-type"].startswith("application/json") and "SPA" not in n.text
        assert (await c.get("/api/whatever")).status_code == 404
        assert (await c.get("/api/v1/health")).json()["status"] == "ok"


async def test_spa_blocks_path_traversal(spa_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=spa_app), base_url="http://t") as c:
        for p in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/assets/../../secret.txt"):
            r = await c.get(p)
            assert "TOP SECRET" not in r.text, p


async def test_no_static_dir_means_plain_404(client):
    r = await client.get("/")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}


async def test_create_app_creates_data_dir(tmp_path):
    s = Settings(database_url=f"sqlite:///{tmp_path / 'nested' / 'dir' / 'g.db'}", static_dir=None)
    app = create_app(s, standard_providers(), start_background=False)
    assert (tmp_path / "nested" / "dir" / "g.db").exists()
    app.state.engine.dispose()


async def test_lifespan_starts_and_stops_background(settings):
    app = create_app(settings, standard_providers(), start_background=True)
    async with app.router.lifespan_context(app):
        assert app.state.scheduler._task is not None and app.state.runner._started
        r = None
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = (await c.post(f"{API}/projects/scan", files=[("files", ("requirements.txt", b"requests==2.31.0\n", "text/plain"))])).json()
            await app.state.runner.wait_idle(10)
            assert (await c.get(f"{API}/scans/{r['scan_id']}")).json()["status"] == "completed"
    assert app.state.scheduler._task is None


async def test_unhandled_exception_is_generic_500(settings, monkeypatch):
    app = mk_app(settings)
    from app.api.v1 import system

    async def boom(*a, **k):
        raise RuntimeError("secret ghp_token Traceback")
    app.router.routes  # noqa: B018
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t") as c:
        monkeypatch.setattr(app.state, "runner", None)  # overview dereferences runner -> AttributeError
        r = await c.get(f"{API}/overview")
        assert r.status_code == 500 and r.json() == {"detail": "Internal server error."}
