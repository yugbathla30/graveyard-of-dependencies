"""GitHub cuts a GraphQL query short when it takes too much effort: the status is still 200, but part of the data
is missing. Missing data must never be read as "nobody works on this project"."""
from __future__ import annotations

import asyncio
import json
import re
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
import respx

from app import cli
from app.core.config import Settings
from app.db.models import Package, Scan
from app.db.session import session_scope
from app.domain import PackageSignals
from app.services.extract import GITHUB_PARTS, github_graphql_extract, github_missing
from app.services.providers.base import ProviderError, RateLimited
from app.services.providers.github import GRAPHQL_BATCH, GithubProvider
from app.services.providers.http import HttpClient
from app.services.scoring.dvi import score
from app.workers.assess import GH_PARALLEL, REPO_FIELDS, Assessor, PipelineContext
from app.workers.pipeline import run_scan

from .conftest import new_scan
from .fakes import FakeGithub, healthy_repo, npm_doc, standard_providers

API = "https://api.github.com"
NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)
WHOLE = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "github_graphql_repo.json").read_text())
FULL = github_graphql_extract(WHOLE, NOW)
ISSUE_SIGNALS = ("contributors_count", "open_issues", "open_prs", "closed_issues_last_365d", "merged_prs_last_365d",
                 "median_issue_response_days")
COMMIT_SIGNALS = tuple(k for k in FULL if k not in ISSUE_SIGNALS + ("repo_status", "repo_name", "stars", "open_items", "estimated"))
TARGET = ("defaultBranchRef", "target")
LIMIT = {"type": "RESOURCE_LIMITS_EXCEEDED", "message": "Resource limits for this query exceeded."}


def put(node, path, value):
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = value


def paths(value, at=()):
    """Every place in the answer where GitHub could have left something out."""
    for key, child in value.items() if isinstance(value, dict) else enumerate(value):
        yield at + (key,)
        if isinstance(child, (dict, list)):
            yield from paths(child, at + (key,))


class Github:
    """Answers queries from the fixture. ``damage(name, alone, node)`` may break a node; it returns the paths that
    GitHub would list as errors."""

    def __init__(self, damage=lambda name, alone, node: ()):
        self.damage, self.queries = damage, []

    def __call__(self, request):
        q = json.loads(request.content)["query"]
        repos = re.findall(r'(r\d): repository\(owner: "o", name: "(\w+)"\)', q)
        parts = {p for p, names in GITHUB_PARTS.items() if names[0] in q}
        self.queries.append(("".join(n for _, n in repos), "+".join(sorted(parts))))
        data, errors = {}, []
        for alias, name in repos:
            other = {n for p, names in GITHUB_PARTS.items() if p not in parts for n in names}
            node = {k: deepcopy(v) for k, v in WHOLE.items() if k not in other}
            errors += [{**LIMIT, "path": [alias, *path]} for path in self.damage(name, len(repos) == 1, node) or ()]
            data[alias] = node or None
        return httpx.Response(200, json={"data": data, **({"errors": errors} if errors else {})})


def rest_commit(c):
    user = c["author"]["user"]
    login = user["login"] if user else ("dependabot[bot]" if "[bot]" in c["author"]["name"] else None)
    return {"commit": {"author": {"name": c["author"]["name"]}, "committer": {"date": c["committedDate"]}},
            "author": {"login": login} if login else None}


def rest(name="b"):
    """The same repository through the REST API."""
    respx.get(f"{API}/repos/o/{name}").respond(200, json={"archived": False, "disabled": False, "stargazers_count": 4821})
    windows = [[rest_commit(c) for c in WHOLE["defaultBranchRef"]["target"][w]["nodes"]] for w in ("recentCommits", "priorCommits")]
    return respx.get(f"{API}/repos/o/{name}/commits").mock(
        side_effect=lambda request: httpx.Response(200, json=windows["until" in request.url.params]))


def pick(signals, keys):
    return {k: signals.get(k) for k in keys}


@pytest_asyncio.fixture
async def github():
    async def no_sleep(_):
        return None
    http = HttpClient(sleep=no_sleep)
    yield GithubProvider(http, token="t")
    await http.aclose()


ABC = [("o", "a"), ("o", "b"), ("o", "c")]


# ---------------------------------------------------------------- noticing and recovering
@respx.mock
async def test_a_full_answer_is_taken_as_it_is(github):
    gh = Github()
    respx.post(f"{API}/graphql").mock(side_effect=gh)
    assert github_missing(WHOLE, NOW) == set()
    assert await github.fetch_repos(ABC, NOW) == dict.fromkeys(ABC, FULL) and gh.queries == [("abc", "commits+issues")]


@respx.mock
async def test_only_the_part_that_was_cut_is_asked_for_again(github):
    def damage(name, alone, node):
        if name == "b" and not alone:
            put(node, TARGET + ("recentCommits", "nodes"), [])
            return [TARGET + ("recentCommits", "nodes")]
    gh = Github(damage)
    respx.post(f"{API}/graphql").mock(side_effect=gh)
    assert await github.fetch_repos(ABC, NOW) == dict.fromkeys(ABC, FULL)
    assert gh.queries == [("abc", "commits+issues"), ("b", "commits")]


@respx.mock
async def test_any_field_can_be_missing_from_the_first_answer(github):
    for path in paths(WHOLE):
        def damage(name, alone, node):
            if name == "b" and not alone:
                put(node, path, None)
                return [path]
        respx.post(f"{API}/graphql").mock(side_effect=Github(damage))
        assert await github.fetch_repos(ABC, NOW) == dict.fromkeys(ABC, FULL), path


@respx.mock
async def test_any_field_can_be_missing_from_both_answers(github):
    rest()
    for path in paths(WHOLE):
        def damage(name, alone, node):
            if name == "b" and path[0] in node:
                put(node, path, None)
                return [path]
        respx.post(f"{API}/graphql").mock(side_effect=Github(damage))
        out = await github.fetch_repos(ABC, NOW)
        assert out[("o", "a")] == out[("o", "c")] == FULL, path
        got = out[("o", "b")]
        assert pick(got, COMMIT_SIGNALS) == pick(FULL, COMMIT_SIGNALS), path  # the REST API knows them
        if path[0] == "defaultBranchRef":
            assert got == FULL, path
        else:
            assert got["missing"] == ["issues"] and set(pick(got, ISSUE_SIGNALS).values()) == {None}, path


@pytest.mark.parametrize("path, value", [
    (("closedIssues", "nodes"), []), (("mergedPrs", "nodes"), []), (("recentIssues", "nodes"), []),
    (("recentIssues", "nodes", 2, "comments", "nodes"), []), (("recentIssues", "nodes", 0), None), (("openPrs",), None),
    (TARGET + ("recentCommits", "nodes"), []), (TARGET + ("priorCommits", "nodes"), []),
    (TARGET + ("recentCommits", "nodes"), None), (TARGET + ("recentCommits", "nodes"), [None] * 5),
    (TARGET + ("recentCommits", "nodes"), WHOLE["defaultBranchRef"]["target"]["recentCommits"]["nodes"][:3]),
    (TARGET + ("recentCommits",), {"totalCount": 0, "nodes": []}),  # yet the newest commit is four days old
    (TARGET + ("recentCommits", "nodes", 1, "author"), None), (TARGET + ("committedDate",), None),
    (TARGET, None), (("defaultBranchRef",), None),
], ids=lambda v: ".".join(map(str, v)) if isinstance(v, tuple) else None)
def test_gaps_are_noticed_even_when_github_reports_no_error(path, value):
    node = deepcopy(WHOLE)
    put(node, path, value)
    part = "commits" if path[0] == "defaultBranchRef" else "issues"
    assert github_missing(node, NOW) == {part} and github_missing(node, NOW, [p for p in GITHUB_PARTS if p != part]) == set()


def test_a_quiet_repository_is_not_mistaken_for_a_gap():
    node = deepcopy(WHOLE)
    node.update({k: {"totalCount": 0, "nodes": []} for k in ("closedIssues", "mergedPrs", "recentIssues")},
                openIssues={"totalCount": 0}, openPrs={"totalCount": 0})
    put(node, TARGET, {"committedDate": "2019-01-01T00:00:00Z", "recentCommits": {"totalCount": 0, "nodes": []},
                       "priorCommits": {"totalCount": 0, "nodes": []}})
    assert github_missing(node, NOW) == set()
    out = github_graphql_extract(node, NOW)
    assert out["commits_last_365d"] == 0 and out["commit_authors_recent"] == {} and out["merged_prs_last_365d"] == 0


def test_cut_commit_lists_do_not_lower_the_score():
    """What a scan of pallets/flask ran into: 14 busy packages all scored exactly 79."""
    people = ["ada", "bob", "carol", "dan", "eve"]

    def commits(first_day):
        return [{"committedDate": (NOW - timedelta(days=first_day + i)).isoformat(), "author": {"name": p, "user": {"login": p}}}
                for i, p in enumerate(people * 20)]
    node = deepcopy(WHOLE)
    put(node, TARGET, {"committedDate": commits(1)[0]["committedDate"], "recentCommits": {"totalCount": 300, "nodes": commits(1)},
                       "priorCommits": {"totalCount": 300, "nodes": commits(370)}})

    def dvi(n):
        dates = [NOW - timedelta(days=30 + 60 * i) for i in range(20)]
        s = PackageSignals("pypi", "p", NOW, latest_version="3.1", release_dates=dates, vulns_checked=True,
                           **{k: v for k, v in github_graphql_extract(n, NOW).items() if k in REPO_FIELDS})
        return score(s).dvi
    whole = dvi(node)
    for window in ("recentCommits", "priorCommits"):
        put(node, TARGET + (window, "nodes"), [])
    assert dvi(node) >= whole >= 85 and github_missing(node, NOW) == {"commits"}


# ---------------------------------------------------------------- answers that do not say what is wrong
@respx.mock
async def test_an_error_without_a_path_puts_every_repository_in_doubt(github):
    gh = Github()

    def respond(request):
        r = gh(request).json()
        return httpx.Response(200, json={**r, "errors": [LIMIT]} if len(r["data"]) > 1 else r)
    respx.post(f"{API}/graphql").mock(side_effect=respond)
    assert await github.fetch_repos(ABC, NOW) == dict.fromkeys(ABC, FULL)
    assert gh.queries[1:] == [(n, p) for n in "abc" for p in ("commits", "issues")]


@respx.mock
async def test_only_github_saying_so_makes_a_repository_missing(github):
    gone = {"type": "NOT_FOUND", "message": "Could not resolve to a Repository"}

    def respond(request):
        data = {a: None for a in re.findall(r"(r\d): repository", json.loads(request.content)["query"])}
        return httpx.Response(200, json={"data": data, "errors": [{**gone, "path": ["r0"]}]})
    respx.post(f"{API}/graphql").mock(side_effect=respond)
    assert await github.fetch_repos(ABC, NOW) == dict.fromkeys(ABC, {"repo_status": "not_found"})

    respx.post(f"{API}/graphql").respond(200, json={"data": {"r0": None}})  # null without a reason
    respx.get(f"{API}/repos/o/a").respond(404)
    assert await github.fetch_repos(ABC[:1], NOW) == {ABC[0]: {"repo_status": "not_found"}}
    respx.get(f"{API}/repos/o/a").respond(502)
    out = await github.fetch_repos(ABC[:1], NOW)
    assert isinstance(out[ABC[0]], ProviderError)


@respx.mock
async def test_a_busy_repository_read_through_rest_keeps_its_issue_data(github):
    def damage(name, alone, node):
        if "defaultBranchRef" in node:
            put(node, TARGET, None)
            return [TARGET]
    respx.post(f"{API}/graphql").mock(side_effect=Github(damage))
    respx.get(f"{API}/repos/o/b").respond(200, json={"archived": True, "stargazers_count": 5})
    page = [rest_commit({"committedDate": "2026-05-01T00:00:00Z", "author": {"name": "Ada", "user": {"login": "ada"}}})] * 100
    respx.get(f"{API}/repos/o/b/commits").respond(200, json=page)
    got = (await github.fetch_repos([("o", "b")], NOW))[("o", "b")]
    assert got["repo_status"] == "archived" and got["commits_last_365d"] == 100 and "commits_last_365d" in got["estimated"]
    assert pick(got, ISSUE_SIGNALS) == pick(FULL, ISSUE_SIGNALS) and "missing" not in got


@respx.mock
async def test_what_is_known_survives_when_rest_refuses_too(github):
    def damage(name, alone, node):
        if name == "b" and "defaultBranchRef" in node:
            put(node, TARGET, None)
            return [TARGET]
    respx.post(f"{API}/graphql").mock(side_effect=Github(damage))
    respx.get(f"{API}/repos/o/b").respond(403, headers={"x-ratelimit-remaining": "0"})
    out = await github.fetch_repos(ABC, NOW)
    got = out[("o", "b")]
    assert out[("o", "a")] == out[("o", "c")] == FULL and got["missing"] == ["commits"]
    assert pick(got, ISSUE_SIGNALS) == pick(FULL, ISSUE_SIGNALS)
    assert got["commits_last_365d"] is None and got["commit_authors_recent"] is None and got["repo_status"] == "active"


# ---------------------------------------------------------------- failures
@respx.mock
@pytest.mark.parametrize("big", ["a", "b", "c"])
async def test_one_repository_that_is_too_big_does_not_cost_the_others(github, big):
    gh = Github()
    respx.post(f"{API}/graphql").mock(
        side_effect=lambda r: httpx.Response(502) if f'name: "{big}"' in json.loads(r.content)["query"] else gh(r))
    respx.get(f"{API}/repos/o/{big}").respond(502)
    out = await github.fetch_repos(ABC, NOW)
    assert isinstance(out.pop(("o", big)), ProviderError) and out == {r: FULL for r in ABC if r[1] != big}


@respx.mock
async def test_the_rest_api_steps_in_when_only_graphql_is_down(github):
    graphql = respx.post(f"{API}/graphql").respond(502)
    for name in "abc":
        rest(name)
    out = await github.fetch_repos(ABC, NOW)
    assert all(pick(v, COMMIT_SIGNALS) == pick(FULL, COMMIT_SIGNALS) and v["missing"] == ["issues"] for v in out.values())
    assert graphql.call_count == 9  # three attempts each: the batch and two repositories, not the third


@respx.mock
async def test_an_outage_is_not_hammered(github):
    graphql = respx.post(f"{API}/graphql").respond(502)
    info = respx.get(url__regex=rf"{API}/repos/.*").respond(502)
    with pytest.raises(ProviderError):
        await github.fetch_repos([("o", f"r{i}") for i in range(30)], NOW)
    assert graphql.call_count == 9 and info.call_count == 3  # three attempts each: the batch, two repositories, REST once


@respx.mock
async def test_a_rate_limit_halfway_keeps_what_is_there_and_ends_the_questions(github):
    def damage(name, alone, node):
        put(node, TARGET, None)
        return [TARGET]
    gh = Github(damage)
    respx.post(f"{API}/graphql").mock(
        side_effect=lambda r: gh(r) if not gh.queries else httpx.Response(403, headers={"x-ratelimit-remaining": "0"}))
    out = await github.fetch_repos(ABC, NOW)  # nothing may go to the REST API here: it is not mocked
    assert len(respx.calls) == 2
    assert all(v["missing"] == ["commits"] and pick(v, ISSUE_SIGNALS) == pick(FULL, ISSUE_SIGNALS) for v in out.values())


@respx.mock
async def test_githubs_other_limit_is_a_rate_limit_too(github):
    respx.post(f"{API}/graphql").respond(200, json={"errors": [{"message": "You have exceeded a secondary rate limit."}]})
    with pytest.raises(RateLimited):
        await github.fetch_repos(ABC, NOW)


# ---------------------------------------------------------------- scans
class Counting:
    has_token = True

    def __init__(self, fail=None):
        self.fail, self.calls, self.now, self.peak = fail, [], 0, 0

    async def fetch_repos(self, repos, now):
        self.calls.append(repos)
        self.now += 1
        self.peak = max(self.peak, self.now)
        await asyncio.sleep(0)
        self.now -= 1
        if self.fail:
            raise self.fail
        return {r: healthy_repo() for r in repos}


async def collect(github, n):
    a = Assessor(PipelineContext(settings=Settings(), session_factory=None, providers=SimpleNamespace(github=github)))
    states = []
    for i in range(n):
        st = a.state("npm", f"p{i}", f"p{i}")
        st.repo, st.fields, st.direct = ("o", f"r{i}"), {"latest_version": "1.0.0"}, True
        states.append(st)
    await a.collect_repos(states)
    return a, states


async def test_queries_are_small_and_few_run_at_once():
    gh = Counting()
    _, states = await collect(gh, 40)
    assert max(map(len, gh.calls)) == GRAPHQL_BATCH and len(gh.calls) == 14 and gh.peak == GH_PARALLEL
    assert all(s.repo_data for s in states)


async def test_a_scan_stops_asking_during_an_outage():
    gh = Counting(ProviderError("api.github.com: HTTP 502"))
    a, _ = await collect(gh, 300)
    assert len(gh.calls) <= 2 * GH_PARALLEL
    assert a.warnings == ["GitHub data was unavailable for 300 package(s)."] and a.partial


async def test_a_scan_says_which_data_is_missing_and_asks_again_next_time(session_factory, settings, clock):
    part = {**healthy_repo(), **dict.fromkeys(ISSUE_SIGNALS), "missing": ["issues"]}
    providers = standard_providers()
    providers.npm.docs = {"lodash": npm_doc("lodash", repo="lodash/lodash")}
    providers.github = FakeGithub(repos={("lodash", "lodash"): part})
    ctx = PipelineContext(settings=settings, session_factory=session_factory, providers=providers, clock=clock)
    files = {"package.json": '{"dependencies": {"lodash": "^1.0.0"}}'}
    for expected in (1, 2):
        scan_id = new_scan(session_factory, files=files, clock=clock)
        await run_scan(scan_id, ctx)
        with session_scope(session_factory) as s:
            scan = s.get(Scan, scan_id)
            assert scan.status == "partially_completed" and any("answered only in part for 1 package" in w for w in scan.warnings)
            pkg = s.query(Package).one()
            assert pkg.confidence == 85 and "missing" not in pkg.signals
        assert len(providers.github.fetch_calls) == expected


def test_the_table_points_out_scores_based_on_little_data():
    row = dict(deprecated=False, archived=False, critical_vulns=0, vuln_count=0, skipped_reason=None,
               deterioration_level="none", ignored=False, classification="healthy")
    assert cli._notes({**row, "confidence": 85}) == ""
    assert cli._notes({**row, "confidence": 55}) == "limited data (55% confidence)"
    assert cli._notes({**row, "confidence": 20, "classification": "insufficient_data"}) == ""
