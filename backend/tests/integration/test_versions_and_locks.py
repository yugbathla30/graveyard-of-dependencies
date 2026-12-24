"""Health belongs to the version a project uses, and lock files say which version that is."""
from __future__ import annotations

import json

import httpx
import pytest
import pytest_asyncio
import respx
from sqlalchemy import inspect, select, text

from app import cli
from app.db.models import HealthSnapshot, Notification, Package, ProjectDependency, Scan
from app.db.session import init_db, session_scope
from app.domain import MODEL_VERSION, Vulnerability
from app.main import create_app
from app.services.providers.base import ProviderError
from app.services.providers.github import GithubProvider
from app.services.providers.http import HttpClient
from app.workers.pipeline import run_scan

from .conftest import new_scan
from .fakes import NOW, FakeGithub, FakeOsv, npm_doc, standard_providers

API = "/api/v1"
OLD, NEW = "4.17.20", "4.17.21"


class VersionedOsv(FakeOsv):
    """Only lodash 4.17.20 is vulnerable, once the advisory is out (``found``)."""

    found = True

    async def query(self, items):
        self.calls.append(list(items))
        bad = [Vulnerability("GHSA-old", "bad", "critical", [], NEW)] if self.found else []
        return {k: (list(bad) if k[1:] == ("lodash", OLD) else []) for k in items}


@pytest.fixture
def providers():
    return standard_providers(osv=VersionedOsv())


def manifest(spec="^4.0.0", **more):
    return json.dumps({"dependencies": {"lodash": spec, **more}})


def npm_lock(version=OLD, **more):
    pk = {"node_modules/lodash": {"version": version}, **{f"node_modules/{k}": {"version": v} for k, v in more.items()}}
    return json.dumps({"lockfileVersion": 3, "packages": {"": {}, **pk}})


def dep(factory, scan_id, name="lodash"):
    with session_scope(factory) as s:
        return s.scalar(select(ProjectDependency).where(ProjectDependency.scan_id == scan_id, ProjectDependency.name == name))


def scan_row(factory, scan_id):
    with session_scope(factory) as s:
        return s.get(Scan, scan_id)


# ---------------------------------------------------------------- one score per version
async def test_projects_on_different_versions_do_not_overwrite_each_other(ctx, session_factory, make_scan):
    a = make_scan(files={"package.json": manifest(OLD)}, name="a")
    await run_scan(a, ctx)
    b = make_scan(files={"package.json": manifest(NEW)}, name="b")
    await run_scan(b, ctx)
    a2 = make_scan(project_id=scan_row(session_factory, a).project_id)
    await run_scan(a2, ctx)
    old, new, again = (dep(session_factory, x) for x in (a, b, a2))
    assert old.dvi == again.dvi == 59 and old.classification == "at_risk" and [v["id"] for v in old.vulns] == ["GHSA-old"]
    assert new.dvi > 80 and new.vulns == []
    with session_scope(session_factory) as s:  # the package itself is described by its latest version
        p = s.scalar(select(Package).where(Package.normalized_name == "lodash"))
        assert p.dvi == new.dvi and p.signals["vulnerabilities"] == []
        assert {x.dvi for x in s.scalars(select(HealthSnapshot).where(HealthSnapshot.package_id == p.id))} == {p.dvi}
    assert scan_row(session_factory, a2).summary["overall_dvi"] == 59


async def test_unchecked_version_does_not_borrow_the_latest_result(ctx, session_factory, make_scan, providers):
    await run_scan(make_scan(files={"package.json": manifest(NEW)}, name="b"), ctx)

    async def down(items):
        raise ProviderError("down")
    providers.osv.query = down
    sid = make_scan(files={"package.json": manifest(OLD)}, name="a")
    await run_scan(sid, ctx)
    assert dep(session_factory, sid).vulns is None  # not "0 vulnerabilities"
    assert scan_row(session_factory, sid).status == "partially_completed"


# ---------------------------------------------------------------- lock files in scans
def gh(files):
    paths = list(files)
    return FakeGithub(trees={("acme", "app"): ("main", paths)}, files={("acme", "app", p): c for p, c in files.items()})


async def github_scan(ctx, providers, session_factory, files):
    providers.github = gh(files)
    sid = new_scan(session_factory, repo="acme/app")
    await run_scan(sid, ctx)
    return sid


async def test_github_scan_uses_the_lock_file(ctx, providers, session_factory):
    sid = await github_scan(ctx, providers, session_factory, {"package.json": manifest(), "package-lock.json": npm_lock()})
    d = dep(session_factory, sid)
    assert (d.resolved_version, d.locked, d.constraint) == (OLD, True, "^4.0.0") and d.dvi == 59
    assert scan_row(session_factory, sid).manifests[0]["lock"] == "package-lock.json"


async def test_without_a_lock_file_the_newest_allowed_version_is_assumed(ctx, providers, session_factory):
    sid = await github_scan(ctx, providers, session_factory, {"package.json": manifest()})
    d = dep(session_factory, sid)
    assert (d.resolved_version, d.locked) == (NEW, False) and "lock" not in scan_row(session_factory, sid).manifests[0]


async def test_transitive_versions_come_from_the_lock_too(ctx, providers, session_factory):
    providers.npm.docs["one"] = npm_doc("one", {"1.0.5": {"two": "^2.0.0"}, "1.2.0": {}}, repo="acme/one")
    files = {"package.json": json.dumps({"dependencies": {"left-pad": "^1.0.0"}}),
             "package-lock.json": json.dumps({"packages": {"": {}, "node_modules/left-pad": {"version": "1.3.0"},
                                                           "node_modules/one": {"version": "1.0.5"}}})}
    sid = await github_scan(ctx, providers, session_factory, files)
    one = dep(session_factory, sid, "one")
    assert one.resolved_version == "1.0.5" and one.locked is True and not one.direct
    assert dep(session_factory, sid, "two") is not None  # 1.0.5 depends on it, 1.2.0 does not
    assert providers.npm.calls.count("one") == 1  # reading an older version's dependencies needs no second download


@pytest.mark.parametrize("lock,words", [("{", "invalid JSON"), (None, "not found")])
async def test_unreadable_lock_file_only_warns(ctx, providers, session_factory, lock, words):
    files = {"package.json": manifest(), "package-lock.json": lock}
    providers.github = gh(files)
    if lock is None:
        del providers.github.files[("acme", "app", "package-lock.json")]
    sid = new_scan(session_factory, repo="acme/app")
    await run_scan(sid, ctx)
    s = scan_row(session_factory, sid)
    assert s.status == "completed" and any("package-lock.json was not used" in w and words in w for w in s.warnings)
    assert dep(session_factory, sid).resolved_version == NEW


async def test_out_of_date_lock_file_warns(ctx, providers, session_factory):
    sid = await github_scan(ctx, providers, session_factory, {"package.json": manifest("^4.17.21"), "package-lock.json": npm_lock()})
    assert dep(session_factory, sid).resolved_version == NEW
    assert any("out of date for lodash" in w for w in scan_row(session_factory, sid).warnings)


# ---------------------------------------------------------------- model changes and alerts
async def test_scores_from_another_model_are_recomputed_and_do_not_alert(ctx, session_factory, make_scan, providers):
    first = make_scan(files={"package.json": manifest(OLD)}, name="a")
    await run_scan(first, ctx)
    with session_scope(session_factory) as s:  # pretend an earlier release of this app wrote these rows
        sc = s.get(Scan, first)
        packages = {k: {**v, "classification": "healthy", "dvi": 90, "deterioration_level": "none", "vuln_ids": []}
                    for k, v in sc.summary["packages"].items()}
        sc.summary = {"overall_dvi": 90, "packages": packages}
        p = s.scalar(select(Package).where(Package.normalized_name == "lodash"))
        p.health = {**p.health, "model_version": "dvi-1.0"}
    calls = len(providers.npm.calls)
    second = make_scan(project_id=scan_row(session_factory, first).project_id)
    await run_scan(second, ctx)
    assert len(providers.npm.calls) > calls  # within the cache TTL, but scored by another model
    with session_scope(session_factory) as s:
        kinds = [n.kind for n in s.scalars(select(Notification))]
        assert s.scalar(select(Package).where(Package.normalized_name == "lodash")).health["model_version"] == MODEL_VERSION
    assert kinds == ["new_vulnerability"]  # a fact; "classification dropped" would only mean "we changed the formula"


# ---------------------------------------------------------------- migration
def test_existing_database_is_upgraded_in_place(tmp_path):
    from alembic import command
    from alembic.config import Config

    from app.api.v1.common import dependency_row
    from app.db.session import BACKEND_DIR, MIGRATIONS_DIR, make_engine, make_session_factory

    engine = make_engine(f"sqlite:///{tmp_path / 'old.db'}")
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0001")
        conn.execute(text("INSERT INTO projects (id, name, source_type, source_ref, created_at) VALUES (1,'p','upload','u','2026-01-01')"))
        conn.execute(text("INSERT INTO scans (id, project_id, status, created_at) VALUES (1,1,'completed','2026-01-01')"))
        conn.execute(text("INSERT INTO packages (id, ecosystem, normalized_name, display_name, dvi, classification, confidence, "
                          "latest_version, signals) VALUES (1,'npm','lodash','lodash',77,'stable',85,'4.17.21','{}')"))
        conn.execute(text("INSERT INTO project_dependencies (id, scan_id, project_id, package_id, name, ecosystem, resolved_version)"
                          " VALUES (1,1,1,1,'lodash','npm','4.17.20')"))
    init_db(engine)
    assert {"dvi", "vulns", "locked"} <= {c["name"] for c in inspect(engine).get_columns("project_dependencies")}
    with session_scope(make_session_factory(engine)) as s:
        row = dependency_row(s.get(ProjectDependency, 1), s.get(Package, 1))
        assert row["dvi"] == 77 and row["classification"] == "stable" and row["locked"] is None  # falls back to the package
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0001")
    assert "dvi" not in {c["name"] for c in inspect(engine).get_columns("project_dependencies")}
    engine.dispose()


# ---------------------------------------------------------------- API
@pytest_asyncio.fixture
async def client(settings, providers, clock):
    app = create_app(settings, providers, start_background=False)
    app.state.runner.ctx.clock = clock
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        c.app = app
        yield c


def upload(*files):
    return [("files", (n, c.encode(), "text/plain")) for n, c in files]


async def test_upload_with_lock_file_and_package_page_for_that_version(client, session_factory):
    r = await client.post(f"{API}/projects/scan", files=upload(("package-lock.json", npm_lock()), ("package.json", manifest())))
    assert r.status_code == 202, r.text
    await client.app.state.runner.wait_idle(5)
    pid = r.json()["project_id"]
    row = next(i for i in (await client.get(f"{API}/projects/{pid}/dependencies")).json()["items"] if i["name"] == "lodash")
    assert (row["resolved_version"], row["locked"], row["dvi"], row["vuln_count"]) == (OLD, True, 59, 1)
    pk = f"{API}/packages/{row['package_id']}"
    latest = (await client.get(pk)).json()
    assert latest["assessed_version"] == NEW and latest["health"]["dvi"] > 80 and latest["vulnerabilities"] == []
    used = (await client.get(pk, params={"version": OLD})).json()
    assert used["assessed_version"] == OLD and used["health"]["dvi"] == 59 and used["vulnerabilities"][0]["fixed_in"] == NEW
    assert (await client.get(pk, params={"version": "0.0.1"})).json()["assessed_version"] == NEW  # never checked
    assert latest["used_by"][0]["resolved_version"] == OLD and latest["used_by"][0]["dvi"] == 59
    # The stored input holds names and versions only, and a re-scan uses it again.
    again = await client.post(f"{API}/projects/{pid}/rescan")
    await client.app.state.runner.wait_idle(5)
    assert dep(client.app.state.session_factory, again.json()["scan_id"]).resolved_version == OLD


async def test_alert_points_at_the_version_the_project_uses(client, providers, clock):
    providers.osv.found = False
    r = await client.post(f"{API}/projects/scan", files=upload(("package.json", manifest(OLD))))
    await client.app.state.runner.wait_idle(5)
    pid = r.json()["project_id"]
    assert (await client.get(f"{API}/projects/{pid}/health")).json()["coverage"]["vulnerabilities_checked"] == 1
    providers.osv.found = True
    clock.advance(hours=25)  # past the cache lifetime
    await client.post(f"{API}/projects/{pid}/rescan")
    await client.app.state.runner.wait_idle(5)
    for alerts in ((await client.get(f"{API}/notifications")).json()["items"], (await client.get(f"{API}/overview")).json()["alerts"]):
        vuln = next(a for a in alerts if a["kind"] == "new_vulnerability")
        assert vuln["resolved_version"] == OLD
        page = (await client.get(f"{API}/packages/{vuln['package_id']}", params={"version": vuln["resolved_version"]})).json()
        assert [v["id"] for v in page["vulnerabilities"]] == ["GHSA-old"]  # the latest version would show none


async def test_project_history_names_the_model_of_each_scan(client):
    r = await client.post(f"{API}/projects/scan", files=upload(("package.json", manifest())))
    await client.app.state.runner.wait_idle(5)
    pid = r.json()["project_id"]
    with session_scope(client.app.state.session_factory) as s:  # as an earlier release stored it
        sc = s.get(Scan, r.json()["scan_id"])
        sc.summary = {k: v for k, v in sc.summary.items() if k != "model_version"}
    await client.post(f"{API}/projects/{pid}/rescan")
    await client.app.state.runner.wait_idle(5)
    history = (await client.get(f"{API}/projects/{pid}/health")).json()["history"]
    assert [h["model_version"] for h in history] == ["dvi-1.0", MODEL_VERSION]


async def test_rescans_move_the_stored_input_instead_of_copying_it(client):
    r = await client.post(f"{API}/projects/scan", files=upload(("package.json", manifest()), ("package-lock.json", npm_lock())))
    await client.app.state.runner.wait_idle(5)
    pid, last = r.json()["project_id"], r.json()["scan_id"]
    for _ in range(3):
        last = (await client.post(f"{API}/projects/{pid}/rescan")).json()["scan_id"]
        await client.app.state.runner.wait_idle(5)
    factory = client.app.state.session_factory
    with session_scope(factory) as s:
        stored = s.scalars(select(Scan.id).where(Scan.project_id == pid, Scan.input.is_not(None))).all()
        assert stored == [last] and [x.status for x in s.scalars(select(Scan))] == ["completed"] * 4
    assert dep(factory, last).resolved_version == OLD  # the last re-scan still had the lock file


async def test_coverage_counts_the_version_in_use(client, providers):
    await client.post(f"{API}/projects/scan", files=upload(("package.json", manifest(NEW))))
    await client.app.state.runner.wait_idle(5)

    async def down(items):
        raise ProviderError("down")
    providers.osv.query = down
    r = await client.post(f"{API}/projects/scan", files=upload(("package.json", manifest(OLD))))
    await client.app.state.runner.wait_idle(5)
    health = (await client.get(f"{API}/projects/{r.json()['project_id']}/health")).json()
    assert health["coverage"]["vulnerabilities_checked"] == 0  # 4.17.21 was checked, 4.17.20 was not


async def test_upload_lock_file_errors(client):
    r = await client.post(f"{API}/projects/scan", files=upload(("package-lock.json", npm_lock())))
    assert r.status_code == 400 and "together with package.json" in r.json()["detail"]
    r = await client.post(f"{API}/projects/scan", files=upload(("package-lock.json", "{"), ("package.json", manifest())))
    assert r.status_code == 400 and "package-lock.json" in r.json()["detail"]


# ---------------------------------------------------------------- CLI
@pytest.fixture
def project(tmp_path, monkeypatch, providers):
    monkeypatch.setattr(cli, "provider_factory", lambda settings: providers)
    (tmp_path / "package.json").write_text(manifest())
    (tmp_path / "package-lock.json").write_text(npm_lock())
    return tmp_path


def run(capsys, *argv):
    code = cli.main([str(a) for a in argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_cli_finds_the_installed_vulnerable_version(project, capsys):
    code, out, err = run(capsys, "scan", project)
    assert code == 1 and OLD in out and "Versions from package-lock.json" in out
    assert "FAIL lodash: critical vulnerability (GHSA-old fixed in 4.17.21)" in err
    (project / "package-lock.json").unlink()
    code, out, _ = run(capsys, "scan", project)
    assert code == 0 and NEW in out and "No lock file found" in out  # what every scan used to conclude


def test_cli_single_manifest_uses_the_lock_file_beside_it(project, capsys):
    code, out, _ = run(capsys, "scan", project / "package.json", "--json")
    data = json.loads(out)
    assert code == 1 and data["lock_files"] == ["package-lock.json"] and data["failing"][0]["critical"][0]["id"] == "GHSA-old"
    assert data["failing"][0]["reasons"] == ["critical vulnerability"]


def test_cli_skips_test_fixtures_unless_asked_for(project, capsys, providers):
    providers.npm.docs["sapper"] = npm_doc("sapper", {"1.0.0": {}}, repo="acme/sapper", deprecated="use kit")
    fixture = project / "test" / "fixtures" / "old-app"
    fixture.mkdir(parents=True)
    (fixture / "package.json").write_text('{"dependencies": {"sapper": "^1.0.0"}}')
    _, out, err = run(capsys, "scan", project, "--ignore", "lodash")
    assert "sapper" not in out + err  # npm's own repository has over a thousand such manifests
    code, out, _ = run(capsys, "scan", fixture)
    assert code == 1 and "sapper" in out


def test_cli_bad_lock_file_warns(project, capsys):
    (project / "package-lock.json").write_text("{")
    code, _, err = run(capsys, "scan", project)
    assert code == 0 and "package-lock.json was not used" in err


@pytest.mark.parametrize("ignore,code", [("lodash", 0), ("npm:lodash", 0), ("a, lodash\nb", 0), ("pypi:lodash", 1), ("", 1), ("lod", 1)])
def test_cli_ignore(project, capsys, ignore, code):
    got, out, err = run(capsys, "scan", project, f"--ignore={ignore}")
    assert got == code and ("ignored" in out) == (code == 0) and ("FAIL" in err) == (code == 1)


def test_cli_summary_is_appended_as_markdown(project, capsys, tmp_path):
    f = tmp_path / "summary.md"
    f.write_text("before\n")
    run(capsys, "scan", project, "--summary", f)
    md = f.read_text()
    assert md.startswith("before\n## Dependency health") and "**Failed**: 1 direct dependencies" in md
    assert "| lodash | 4.17.20 | 4.17.21 | 59 | at_risk | 1 critical vuln |" in md
    code, _, err = run(capsys, "scan", project, "--summary", tmp_path / "no" / "dir.md", "--ignore", "lodash")
    assert code == 0 and "could not write the summary" in err


def test_cli_outage_does_not_fail_the_build(project, capsys, providers):
    providers.github.fail = ProviderError("down")
    providers.osv.query = None  # calling it raises, like any other outage
    providers.npm.docs["lodash"] = npm_doc("lodash", {OLD: {}, "4.17.0": {}}, last_release_days=4000, repo="lodash/lodash")
    code, out, err = run(capsys, "scan", project, "--fail-under", "90")
    assert code == 0 and "insufficient_data" in out and "warning:" in err


# ---------------------------------------------------------------- GitHub token
@pytest_asyncio.fixture
async def github():
    async def no_sleep(_):
        return None
    http = HttpClient(sleep=no_sleep)
    yield GithubProvider(http, token="t")
    await http.aclose()


@respx.mock
async def test_rejected_token_fails_at_once(github):
    route = respx.post("https://api.github.com/graphql").respond(401)
    with pytest.raises(ProviderError):
        await github.fetch_repos([("o", f"r{i}") for i in range(10)], NOW)
    assert route.call_count == 1


@respx.mock
async def test_withdrawn_advisories_are_ignored():
    from app.services.providers.osv import OsvProvider

    respx.post("https://api.osv.dev/v1/querybatch").respond(200, json={"results": [{"vulns": [{"id": "GHSA-a"}, {"id": "GHSA-b"}]}]})
    respx.get("https://api.osv.dev/v1/vulns/GHSA-a").respond(200, json={"id": "GHSA-a", "withdrawn": "2024-01-01T00:00:00Z"})
    respx.get("https://api.osv.dev/v1/vulns/GHSA-b").respond(200, json={"id": "GHSA-b"})
    http = HttpClient()
    out = await OsvProvider(http).query([("npm", "p", "1.0.0")])
    await http.aclose()
    assert [v.id for v in out[("npm", "p", "1.0.0")]] == ["GHSA-b"]
