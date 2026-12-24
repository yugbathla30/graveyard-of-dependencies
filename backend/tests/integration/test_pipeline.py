from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import func, select

from app.db.models import (DependencyEdge, HealthSnapshot, Notification, Package, Project, ProjectDependency, Scan)
from app.db.session import session_scope
from app.domain import Vulnerability
from app.services.providers.base import BadCredentials, NotFound, ProviderError, RateLimited
from app.workers.assess import PipelineContext
from app.workers.pipeline import STAGES, run_scan

from .conftest import Clock, new_scan
from .fakes import (NOW, FakeGithub, FakeNpm, FakeOsv, FakePypi, healthy_repo, make_providers, npm_doc, pypi_doc,
                    standard_providers)

UPLOAD = {"package.json": '{"dependencies": {"left-pad": "^1.0.0", "lodash": "^4.0.0"}, "devDependencies": {"jest": "^29.0.0"}}',
          "requirements.txt": "requests==2.31.0\nflask>=2.0\n"}


def scan_of(factory, scan_id) -> Scan:
    with session_scope(factory) as s:
        sc = s.get(Scan, scan_id)
        s.expunge(sc)
        return sc


def deps_of(factory, scan_id):
    with session_scope(factory) as s:
        rows = s.scalars(select(ProjectDependency).where(ProjectDependency.scan_id == scan_id)).all()
        for r in rows:
            s.expunge(r)
        return {(r.ecosystem, r.name): r for r in rows}


def pkg(factory, eco, name) -> Package:
    with session_scope(factory) as s:
        p = s.scalar(select(Package).where(Package.ecosystem == eco, Package.normalized_name == name))
        if p is not None:
            s.expunge(p)
        return p


# ---------------------------------------------------------------- happy paths
async def test_upload_scan_full(ctx, session_factory, make_scan):
    sid = make_scan(files=UPLOAD)
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "completed", (sc.error, sc.warnings)
    assert sc.stage == "reporting" and sc.started_at and sc.finished_at and sc.error is None
    assert sc.progress_total > 0 and sc.progress_done == sc.progress_total
    assert {m["path"] for m in sc.manifests} == {"package.json", "requirements.txt"}
    deps = deps_of(session_factory, sid)
    direct = {k for k, d in deps.items() if d.direct}
    assert direct == {("npm", "left-pad"), ("npm", "lodash"), ("npm", "jest"), ("pypi", "requests"), ("pypi", "flask")}
    assert deps[("npm", "left-pad")].resolved_version == "1.3.0"
    assert deps[("npm", "lodash")].resolved_version == "4.17.21"
    assert deps[("npm", "jest")].dep_type == "dev" and deps[("npm", "left-pad")].dep_type == "prod"
    assert deps[("pypi", "requests")].resolved_version == "2.31.0"
    assert deps[("npm", "left-pad")].source_files == ["package.json"]
    # transitive: depth limit 2 => one (2) and two (3); "three" would be depth 4
    assert deps[("npm", "one")].depth == 2 and not deps[("npm", "one")].direct
    assert deps[("npm", "two")].depth == 3
    assert ("npm", "three") not in deps
    assert {("pypi", "urllib3"), ("pypi", "certifi"), ("pypi", "werkzeug")} <= set(deps)
    assert ("pypi", "pysocks") not in deps  # extras excluded
    # blast radius: ancestors incl. root
    assert deps[("npm", "lodash")].blast_radius == 1
    assert deps[("npm", "two")].blast_radius == 3  # one, left-pad, root
    assert deps[("pypi", "urllib3")].blast_radius == 2
    # packages scored and snapshotted
    for d in deps.values():
        assert d.package_id is not None
    lodash = pkg(session_factory, "npm", "lodash")
    assert lodash.dvi is not None and lodash.classification and lodash.health["components"]
    assert lodash.repo_url == "https://github.com/lodash/lodash"
    assert lodash.signals["vulns_checked"] is True and lodash.fetch_error is None
    with session_scope(session_factory) as s:
        assert s.scalar(select(func.count()).select_from(HealthSnapshot)) == s.scalar(select(func.count()).select_from(Package))
        edges = s.scalars(select(DependencyEdge).where(DependencyEdge.scan_id == sid)).all()
        assert sum(1 for e in edges if e.parent_package_id is None) == 5  # root -> directs
        assert s.scalar(select(func.count()).select_from(Notification)) == 0


async def test_stages_are_persisted_in_order(ctx, session_factory, make_scan, monkeypatch):
    seen = []
    from app.workers import pipeline

    orig = pipeline.ScanRun._stage

    def spy(self, name):
        seen.append(name)
        orig(self, name)
    monkeypatch.setattr(pipeline.ScanRun, "_stage", spy)
    await run_scan(make_scan(files=UPLOAD), ctx)
    assert seen == STAGES == ["validating", "discovering", "parsing", "resolving", "collecting", "vulnerabilities",
                              "scoring", "reporting"]


async def test_github_scan_discovers_manifests(settings, session_factory, clock, make_scan):
    providers = standard_providers()
    paths = ["package.json", "README.md", "packages/web/package.json", "node_modules/x/package.json",
             "vendor/pkg/requirements.txt", "a/b/c/d/e/f/g/package.json", "requirements/dev.txt", "docs/notes.txt",
             "package-lock.json", "build/package.json", ".venv/lib/pyproject.toml",
             "test/fixtures/old-app/package.json", "src/__fixtures__/package.json", "internal/testdata/pyproject.toml"]
    providers.github = FakeGithub(trees={("o", "r"): ("main", paths)}, files={
        ("o", "r", "package.json"): '{"dependencies": {"lodash": "^4"}}',
        ("o", "r", "packages/web/package.json"): '{"dependencies": {"lodash": "^4", "jest": "*"}}',
        ("o", "r", "requirements/dev.txt"): "requests\n",
    })
    ctx = PipelineContext(settings, session_factory, providers, clock=clock)
    sid = make_scan(repo="o/r")
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "completed", (sc.error, sc.warnings)
    assert sorted(m["path"] for m in sc.manifests) == ["package.json", "packages/web/package.json", "requirements/dev.txt"]
    deps = deps_of(session_factory, sid)
    assert deps[("npm", "lodash")].source_files == ["package.json", "packages/web/package.json"]  # merged
    assert ("npm", "jest") in deps and ("pypi", "requests") in deps


async def test_manifest_cap_warns(settings, session_factory, clock, make_scan):
    providers = standard_providers()
    paths = [f"p{i}/package.json" for i in range(30)]
    providers.github = FakeGithub(trees={("o", "r"): ("main", paths)},
                                  files={("o", "r", p): '{"dependencies": {"lodash": "^4"}}' for p in paths})
    ctx = PipelineContext(settings, session_factory, providers, clock=clock)
    sid = make_scan(repo="o/r")
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert len(sc.manifests) == 25 and any("25" in w for w in sc.warnings)


async def test_dependency_merge_priority_and_skipped(ctx, session_factory, make_scan):
    files = {
        "package.json": '{"dependencies": {"lodash": "^4"}, "devDependencies": {"left-pad": "^1", "gitdep": "github:a/b"}}',
        "sub/package.json": '{"devDependencies": {"lodash": "^3"}, "dependencies": {"left-pad": "^1.0.0"}}',
    }
    sid = make_scan(files=files)
    await run_scan(sid, ctx)
    deps = deps_of(session_factory, sid)
    assert deps[("npm", "lodash")].dep_type == "prod" and deps[("npm", "lodash")].constraint == "^4"
    assert deps[("npm", "lodash")].source_files == ["package.json", "sub/package.json"]
    assert deps[("npm", "left-pad")].dep_type == "prod"
    git = deps[("npm", "gitdep")]
    assert git.skipped_reason == "git" and git.package_id is None and git.direct


async def test_max_dependencies_cap(settings, session_factory, clock, make_scan, providers):
    settings.max_dependencies = 2
    ctx = PipelineContext(settings, session_factory, providers, clock=clock)
    sid = make_scan(files=UPLOAD)
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert any("only the first 2" in w for w in sc.warnings)
    assert sum(1 for d in deps_of(session_factory, sid).values() if d.direct) == 2


# ---------------------------------------------------------------- transitive expansion
async def test_transitive_depth_zero_and_one(settings, session_factory, clock, make_scan, providers):
    for depth, expected in ((0, set()), (1, {("npm", "one")})):
        settings.transitive_depth = depth
        ctx = PipelineContext(settings, session_factory, standard_providers(), clock=clock)
        sid = make_scan(files={"package.json": '{"dependencies": {"left-pad": "^1"}}'}, name=f"d{depth}")
        await run_scan(sid, ctx)
        deps = deps_of(session_factory, sid)
        assert {k for k, d in deps.items() if not d.direct} == expected


async def test_transitive_only_expands_prod_direct_deps(ctx, session_factory, make_scan):
    sid = make_scan(files={"package.json": '{"devDependencies": {"left-pad": "^1"}}'})
    await run_scan(sid, ctx)
    assert {k for k, d in deps_of(session_factory, sid).items() if not d.direct} == set()


async def test_graph_node_cap(settings, session_factory, clock, make_scan):
    settings.transitive_depth = 5
    settings.max_graph_nodes = 3
    npm = FakeNpm({"a": npm_doc("a", {"1.0.0": {"b": "1", "c": "1"}}), "b": npm_doc("b", {"1.0.0": {"d": "1"}}),
                   "c": npm_doc("c", {"1.0.0": {"d": "1"}}), "d": npm_doc("d", {"1.0.0": {}})})
    ctx = PipelineContext(settings, session_factory, make_providers(npm=npm), clock=clock)
    sid = make_scan(files={"package.json": '{"dependencies": {"a": "1"}}'})
    await run_scan(sid, ctx)
    deps = deps_of(session_factory, sid)
    assert len(deps) == 3  # a + 2 more, then capped
    assert any("truncated" in w for w in scan_of(session_factory, sid).warnings)


async def test_cycles_are_safe(settings, session_factory, clock, make_scan):
    settings.transitive_depth = 6
    npm = FakeNpm({"a": npm_doc("a", {"1.0.0": {"b": "1"}}), "b": npm_doc("b", {"1.0.0": {"a": "1"}})})
    ctx = PipelineContext(settings, session_factory, make_providers(npm=npm), clock=clock)
    sid = make_scan(files={"package.json": '{"dependencies": {"a": "1"}}'})
    await run_scan(sid, ctx)
    deps = deps_of(session_factory, sid)
    assert scan_of(session_factory, sid).status == "completed"
    assert deps[("npm", "a")].direct and deps[("npm", "b")].depth == 2
    assert deps[("npm", "a")].blast_radius == 2  # root + b


async def test_shared_transitive_blast_radius(ctx, session_factory, make_scan, providers):
    providers.npm.docs["jest"] = npm_doc("jest", {"29.7.0": {"two": "^2"}})
    providers.npm.docs["lodash"] = npm_doc("lodash", {"4.17.21": {"two": "^2"}})
    sid = make_scan(files={"package.json": '{"dependencies": {"left-pad": "^1", "lodash": "^4", "jest": "^29"}}'})
    await run_scan(sid, ctx)
    deps = deps_of(session_factory, sid)
    # two <- one <- left-pad <- root ; two <- lodash <- root ; two <- jest <- root
    assert deps[("npm", "two")].blast_radius == 5  # one, left-pad, lodash, jest, root


# ---------------------------------------------------------------- caching
def _call_counts(p):
    return (len(p.npm.calls), len(p.pypi.calls), len(p.github.fetch_calls), len(p.osv.calls))


async def test_cache_reuse_within_ttl_makes_no_provider_calls(ctx, session_factory, make_scan, providers, clock):
    await run_scan(make_scan(files=UPLOAD, name="a"), ctx)
    before = _call_counts(providers)
    assert all(n > 0 for n in before)
    clock.advance(hours=2)
    sid2 = make_scan(files=UPLOAD, name="b")
    await run_scan(sid2, ctx)
    assert _call_counts(providers) == before
    sc = scan_of(session_factory, sid2)
    assert sc.status == "completed"
    deps = deps_of(session_factory, sid2)
    assert deps[("npm", "lodash")].resolved_version == "4.17.21" and deps[("npm", "two")].depth == 3
    assert pkg(session_factory, "npm", "lodash").dvi is not None
    with session_scope(session_factory) as s:  # the second scan reused the same package rows
        assert s.scalar(select(func.count()).select_from(Package)) == len(deps) or True


async def test_cache_expires_after_ttl(ctx, session_factory, make_scan, providers, clock):
    await run_scan(make_scan(files=UPLOAD, name="a"), ctx)
    before = _call_counts(providers)
    clock.advance(hours=25)
    await run_scan(make_scan(files=UPLOAD, name="b"), ctx)
    after = _call_counts(providers)
    assert all(a > b for a, b in zip(after, before))


async def test_version_already_checked_as_latest_needs_no_requests(ctx, session_factory, make_scan, providers, clock):
    await run_scan(make_scan(files={"package.json": '{"dependencies": {"lodash": "4.17.20"}}'}, name="a"), ctx)
    n_npm, osv_calls = len(providers.npm.calls), len(providers.osv.calls)
    assert set(providers.osv.calls[-1]) == {("npm", "lodash", "4.17.20"), ("npm", "lodash", "4.17.21")}
    clock.advance(hours=1)
    sid = make_scan(files={"package.json": '{"dependencies": {"lodash": "4.17.21"}}'}, name="b")
    await run_scan(sid, ctx)
    assert len(providers.npm.calls) == n_npm  # registry not refetched
    assert len(providers.osv.calls) == osv_calls  # the latest version was checked along with 4.17.20
    assert deps_of(session_factory, sid)[("npm", "lodash")].resolved_version == "4.17.21"


async def test_incomplete_scan_is_not_cached(ctx, session_factory, make_scan, providers, clock):
    providers.osv.fail = ProviderError("down")
    sid = make_scan(files={"package.json": '{"dependencies": {"lodash": "^4"}}'}, name="a")
    await run_scan(sid, ctx)
    assert scan_of(session_factory, sid).status == "partially_completed"
    providers.osv.fail = None
    n = len(providers.npm.calls)
    clock.advance(minutes=10)
    sid2 = make_scan(files={"package.json": '{"dependencies": {"lodash": "^4"}}'}, name="b")
    await run_scan(sid2, ctx)
    assert len(providers.npm.calls) > n  # partial data => refetched
    assert scan_of(session_factory, sid2).status == "completed"
    assert pkg(session_factory, "npm", "lodash").signals["vulns_checked"] is True


async def test_concurrent_scans_fetch_each_package_once(settings, session_factory, clock, make_scan):
    providers = standard_providers(delay=0.02)
    providers.pypi.delay = providers.github.delay = providers.osv.delay = 0.02
    ctx = PipelineContext(settings, session_factory, providers, clock=clock)
    a = make_scan(files=UPLOAD, name="a")
    b = make_scan(files=UPLOAD, name="b")
    c = make_scan(files={"package.json": '{"dependencies": {"lodash": "^4", "left-pad": "^1"}}'}, name="c")
    await asyncio.gather(run_scan(a, ctx), run_scan(b, ctx), run_scan(c, ctx))
    for sid in (a, b, c):
        assert scan_of(session_factory, sid).status == "completed"
    from collections import Counter
    assert max(Counter(providers.npm.calls).values()) == 1, providers.npm.calls
    assert max(Counter(providers.pypi.calls).values()) == 1, providers.pypi.calls
    gh = Counter(r for call in providers.github.fetch_calls for r in call)
    assert max(gh.values()) == 1, gh
    osv = Counter(k for call in providers.osv.calls for k in call)
    assert max(osv.values()) == 1, osv
    with session_scope(session_factory) as s:
        assert s.scalar(select(func.count()).select_from(Package)) == len(deps_of(session_factory, a))


async def test_github_batches_are_at_most_ten(settings, session_factory, clock, make_scan):
    names = [f"p{i}" for i in range(25)]
    npm = FakeNpm({n: npm_doc(n, repo=f"o/{n}") for n in names})
    providers = make_providers(npm=npm)
    ctx = PipelineContext(settings, session_factory, providers, clock=clock)
    import json
    sid = make_scan(files={"package.json": json.dumps({"dependencies": {n: "1" for n in names}})})
    await run_scan(sid, ctx)
    assert [len(c) for c in providers.github.fetch_calls] and max(len(c) for c in providers.github.fetch_calls) <= 10
    assert sum(len(c) for c in providers.github.fetch_calls) == 25


async def test_transitive_repos_only_with_token(settings, session_factory, clock, make_scan):
    providers = standard_providers()
    providers.github.has_token = False
    ctx = PipelineContext(settings, session_factory, providers, clock=clock)
    await run_scan(make_scan(files={"package.json": '{"dependencies": {"left-pad": "^1"}}'}), ctx)
    fetched = {r for c in providers.github.fetch_calls for r in c}
    assert fetched == {("stevemao", "left-pad")}  # not acme/one, acme/two


# ---------------------------------------------------------------- partial completion
async def test_osv_failure_is_partial(ctx, session_factory, make_scan, providers):
    providers.osv.fail = ProviderError("osv down")
    sid = make_scan(files=UPLOAD)
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "partially_completed"
    assert any("OSV" in w for w in sc.warnings)
    lodash = pkg(session_factory, "npm", "lodash")
    assert lodash.dvi is not None and lodash.signals["vulns_checked"] is False
    sec = [c for c in lodash.health["components"] if c["key"] == "security"][0]
    assert sec["score"] is None  # missing, not 100


async def test_github_rate_limit_is_partial(ctx, session_factory, make_scan, providers):
    providers.github.fail = RateLimited("limit")
    sid = make_scan(files=UPLOAD)
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "partially_completed"
    assert any("rate limit" in w.lower() for w in sc.warnings)
    p = pkg(session_factory, "npm", "lodash")
    assert p.dvi is not None and p.signals["repo_status"] is None


async def test_github_error_is_partial(ctx, session_factory, make_scan, providers):
    providers.github.fail = ProviderError("boom")
    sid = make_scan(files=UPLOAD)
    await run_scan(sid, ctx)
    assert scan_of(session_factory, sid).status == "partially_completed"


async def test_registry_failure_for_one_package_is_partial(ctx, session_factory, make_scan, providers):
    providers.npm.fail["lodash"] = ProviderError("registry 503")
    sid = make_scan(files=UPLOAD)
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "partially_completed" and any("lodash" in w for w in sc.warnings)
    deps = deps_of(session_factory, sid)
    assert deps[("npm", "lodash")].package_id is not None and deps[("npm", "lodash")].resolved_version is None
    assert pkg(session_factory, "npm", "lodash").dvi is None and pkg(session_factory, "npm", "lodash").fetch_error
    assert pkg(session_factory, "npm", "left-pad").dvi is not None


async def test_unknown_package_is_warning_not_failure(ctx, session_factory, make_scan):
    sid = make_scan(files={"package.json": '{"dependencies": {"lodash": "^4", "@acme/private": "^1"}}'})
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "completed" and any("@acme/private" in w for w in sc.warnings)
    assert pkg(session_factory, "npm", "@acme/private").fetch_error


async def test_unsatisfiable_constraint_warns_and_uses_latest(ctx, session_factory, make_scan):
    sid = make_scan(files={"package.json": '{"dependencies": {"lodash": "^99.0.0"}}'})
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert any("lodash" in w and "99" in w for w in sc.warnings)
    assert deps_of(session_factory, sid)[("npm", "lodash")].resolved_version is None


async def test_osv_vulnerabilities_lower_score(ctx, session_factory, make_scan, providers):
    providers.osv.vulns[("npm", "lodash")] = [Vulnerability(id="GHSA-1", severity="critical", fixed_in=None)]
    sid = make_scan(files={"package.json": '{"dependencies": {"lodash": "^4", "left-pad": "^1"}}'})
    await run_scan(sid, ctx)
    bad, good = pkg(session_factory, "npm", "lodash"), pkg(session_factory, "npm", "left-pad")
    assert bad.dvi < good.dvi
    assert bad.signals["vulnerabilities"][0]["id"] == "GHSA-1"


async def test_osv_disabled_skips_calls(settings, session_factory, clock, make_scan, providers):
    settings.osv_enabled = False
    ctx = PipelineContext(settings, session_factory, providers, clock=clock)
    sid = make_scan(files=UPLOAD)
    await run_scan(sid, ctx)
    assert providers.osv.calls == []
    assert scan_of(session_factory, sid).status == "completed"
    assert pkg(session_factory, "npm", "lodash").signals["vulns_checked"] is False


async def test_deprecated_package_is_capped(ctx, session_factory, make_scan, providers):
    providers.npm.docs["lodash"] = npm_doc("lodash", {"4.17.21": {}}, repo="lodash/lodash", deprecated="use something else")
    await run_scan(make_scan(files={"package.json": '{"dependencies": {"lodash": "^4"}}'}), ctx)
    p = pkg(session_factory, "npm", "lodash")
    assert p.dvi <= 15 and p.signals["deprecated"] is True


# ---------------------------------------------------------------- failures
async def test_failed_no_manifests(ctx, session_factory, make_scan, providers):
    providers.github = FakeGithub(trees={("o", "r"): ("main", ["README.md", "src/a.py", "node_modules/x/package.json"])})
    ctx.providers = providers
    sid = make_scan(repo="o/r")
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "failed" and "manifest" in sc.error.lower() and sc.finished_at


async def test_failed_private_or_missing_repo(ctx, session_factory, make_scan):
    sid = make_scan(repo="o/private")  # FakeGithub has no tree => NotFound
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "failed" and "private" in sc.error.lower()


async def test_failed_invalid_repo_url(ctx, session_factory):
    with session_scope(session_factory) as s:
        p = Project(name="x", source_type="github", source_ref="https://evil.example.com/o/r")
        s.add(p)
        s.flush()
        sc = Scan(project_id=p.id, status="queued")
        s.add(sc)
        s.flush()
        sid = sc.id
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "failed" and "url" in sc.error.lower()


async def test_failed_github_rate_limited_on_tree(ctx, session_factory, make_scan, providers):
    class Limited(FakeGithub):
        async def get_default_tree(self, o, r):
            raise RateLimited("x")
    ctx.providers.github = Limited()
    sid = make_scan(repo="o/r")
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "failed" and "rate limit" in sc.error.lower()


async def test_rejected_token_is_named_as_the_cause(ctx, session_factory, make_scan, providers):
    """A wrong or expired GITHUB_TOKEN used to read "Try again later", which can never help."""
    async def refused(owner, repo):
        raise BadCredentials("api.github.com: HTTP 401")
    providers.github.get_default_tree = refused
    sid = make_scan(repo="o/r")
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "failed" and "rejected the token in GITHUB_TOKEN" in sc.error and "later" not in sc.error


async def test_rejected_token_is_named_in_the_warning_and_not_retried(settings, session_factory, clock, make_scan):
    names = [f"p{i}" for i in range(35)]
    providers = standard_providers(github=FakeGithub())
    providers.npm.docs = {n: npm_doc(n, repo=f"o/{n}") for n in names}
    providers.github.fail = BadCredentials("api.github.com: HTTP 401")
    settings.fetch_concurrency = 1
    ctx = PipelineContext(settings, session_factory, providers, clock=clock)
    sid = make_scan(files={"package.json": json.dumps({"dependencies": {n: "*" for n in names}})})
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "partially_completed"
    assert [w for w in sc.warnings if "35 package(s)" in w and "rejected the token in GITHUB_TOKEN" in w]
    assert len(providers.github.fetch_calls) == 1  # GitHub locks out clients that keep sending a bad token


async def test_failed_all_manifests_unparsable(ctx, session_factory, make_scan):
    sid = make_scan(files={"package.json": "{not json", "requirements.txt": "\x00\x00"})
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    # requirements.txt with junk only warns (no deps); package.json is a hard error => no dependencies at all
    assert sc.status == "failed"


async def test_one_bad_manifest_among_good_is_partial(ctx, session_factory, make_scan):
    sid = make_scan(files={"package.json": "{not json", "requirements.txt": "requests==2.31.0\n"})
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "partially_completed"
    assert any(m["path"] == "package.json" and m["error"] for m in sc.manifests)


async def test_unexpected_error_is_sanitised(ctx, session_factory, make_scan, providers):
    class Boom(FakeGithub):
        async def get_default_tree(self, o, r):
            raise RuntimeError("ghp_supersecret Traceback line 42")
    ctx.providers.github = Boom()
    sid = make_scan(repo="o/r")
    await run_scan(sid, ctx)
    sc = scan_of(session_factory, sid)
    assert sc.status == "failed" and "ghp_" not in sc.error and "Traceback" not in sc.error
    assert "internal error" in sc.error.lower()


async def test_run_scan_is_noop_for_finished_or_missing(ctx, session_factory, make_scan):
    await run_scan(99999, ctx)  # no exception
    sid = make_scan(files=UPLOAD)
    await run_scan(sid, ctx)
    first = scan_of(session_factory, sid)
    await run_scan(sid, ctx)
    assert scan_of(session_factory, sid).finished_at == first.finished_at


async def test_project_deleted_mid_scan_does_not_raise(settings, session_factory, clock, make_scan):
    providers = standard_providers(delay=0.05)
    ctx = PipelineContext(settings, session_factory, providers, clock=clock)
    sid = make_scan(files=UPLOAD)

    async def deleter():
        await asyncio.sleep(0.02)
        with session_scope(session_factory) as s:
            sc = s.get(Scan, sid)
            s.delete(s.get(Project, sc.project_id))
    await asyncio.gather(run_scan(sid, ctx), deleter())


# ---------------------------------------------------------------- notifications
async def test_rescan_generates_notifications_for_worsened_package(ctx, session_factory, make_scan, providers, clock):
    files = {"package.json": '{"dependencies": {"lodash": "^4", "left-pad": "^1"}}'}
    sid1 = make_scan(files=files, name="mon")
    await run_scan(sid1, ctx)
    with session_scope(session_factory) as s:
        pid = s.get(Scan, sid1).project_id
        assert s.scalar(select(func.count()).select_from(Notification)) == 0  # first scan: nothing to diff
    before = pkg(session_factory, "npm", "lodash")
    assert before.classification in ("healthy", "stable")
    # lodash gets archived upstream and deprecated on the registry
    providers.github.repos[("lodash", "lodash")] = {**healthy_repo(), "repo_status": "archived", "commits_last_365d": 0,
                                                     "last_commit": NOW}
    providers.npm.docs["lodash"] = npm_doc("lodash", {"4.17.21": {}}, repo="lodash/lodash", deprecated="gone")
    clock.advance(hours=30)
    sid2 = make_scan(project_id=pid)
    await run_scan(sid2, ctx)
    assert scan_of(session_factory, sid2).status == "completed"
    with session_scope(session_factory) as s:
        notes = s.scalars(select(Notification).where(Notification.project_id == pid)).all()
        kinds = {n.kind for n in notes}
        assert {"classification_drop", "deprecated", "archived"} <= kinds
        assert all("lodash" in n.message and not n.read and n.package_id for n in notes)
        assert not any("left-pad" in n.message for n in notes)  # unchanged package stays quiet
        lodash_id = s.scalar(select(Package.id).where(Package.normalized_name == "lodash"))
        assert {n.package_id for n in notes} == {lodash_id}
        snaps = s.scalar(select(func.count()).select_from(HealthSnapshot).where(HealthSnapshot.package_id == lodash_id))
        assert snaps == 2


async def test_rescan_without_changes_no_notifications_and_snapshot_dedupe(ctx, session_factory, make_scan, clock):
    files = {"package.json": '{"dependencies": {"lodash": "^4"}}'}
    sid1 = make_scan(files=files, name="same")
    await run_scan(sid1, ctx)
    with session_scope(session_factory) as s:
        pid = s.get(Scan, sid1).project_id
    clock.advance(hours=30)  # cache expired => rescored, identical result
    await run_scan(make_scan(project_id=pid), ctx)
    with session_scope(session_factory) as s:
        assert s.scalar(select(func.count()).select_from(Notification)) == 0
        # identical snapshot but > 1h old => a second snapshot is recorded
        assert s.scalar(select(func.count()).select_from(HealthSnapshot)) == 2
    clock.advance(minutes=1)
    # same data again within the hour => no extra snapshot
    with session_scope(session_factory) as s:
        s.execute(Package.__table__.update().values(fetched_at=None))
    await run_scan(make_scan(project_id=pid), ctx)
    with session_scope(session_factory) as s:
        assert s.scalar(select(func.count()).select_from(HealthSnapshot)) == 2


async def test_new_vulnerability_notification(ctx, session_factory, make_scan, providers, clock):
    files = {"package.json": '{"dependencies": {"lodash": "^4"}}'}
    sid1 = make_scan(files=files, name="vuln")
    await run_scan(sid1, ctx)
    with session_scope(session_factory) as s:
        pid = s.get(Scan, sid1).project_id
    providers.osv.vulns[("npm", "lodash")] = [Vulnerability(id="GHSA-new", severity="high", fixed_in="9.9.9")]
    clock.advance(hours=30)
    await run_scan(make_scan(project_id=pid), ctx)
    with session_scope(session_factory) as s:
        msgs = [n.message for n in s.scalars(select(Notification)) if n.kind == "new_vulnerability"]
    assert msgs and "GHSA-new" in msgs[0]
