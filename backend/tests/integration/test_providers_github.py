from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import respx

from app.services.providers.base import NotFound, ProviderError, RateLimited, ResponseTooLarge
from app.services.providers.github import GithubProvider
from app.services.providers.http import HttpClient

FIX = Path(__file__).resolve().parents[1] / "fixtures"
NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)
GQL = "https://api.github.com/graphql"


def fx(name):
    return json.loads((FIX / name).read_text())


async def _noop(_s):
    return None


@pytest.fixture
async def http():
    c = HttpClient(sleep=_noop)
    yield c
    await c.aclose()


@pytest.fixture
def gh(http):
    return GithubProvider(http, token="ghp_secret_token_value")


@pytest.fixture
def gh_anon(http):
    return GithubProvider(http, token=None)


def test_has_token_and_repr_never_leaks(http):
    assert GithubProvider(http, token="t").has_token and not GithubProvider(http).has_token
    assert "ghp_" not in repr(GithubProvider(http, token="ghp_abc"))


def _gql_responder(nodes_by_alias=None, errors=None):
    def respond(request: httpx.Request):
        q = json.loads(request.content)["query"]
        data = {}
        for i in range(10):
            if f"r{i}:" in q:
                data[f"r{i}"] = deepcopy((nodes_by_alias or {}).get(f"r{i}", fx("github_graphql_repo.json")))
        body = {"data": data}
        if errors:
            body["errors"] = errors
        return httpx.Response(200, json=body)
    return respond


@respx.mock
async def test_graphql_batches_three_repos_per_query(gh):
    route = respx.post(GQL).mock(side_effect=_gql_responder())
    repos = [("o", f"r{i}") for i in range(8)]
    out = await gh.fetch_repos(repos, NOW)
    assert route.call_count == 3
    assert set(out) == set(repos)
    sizes = []
    for call in route.calls:
        q = json.loads(call.request.content)["query"]
        aliases = [a for a in (f"r{i}:" for i in range(12)) if a in q]
        sizes.append(len(aliases))
        assert call.request.headers["authorization"] == "Bearer ghp_secret_token_value"
    assert sizes == [3, 3, 2]
    assert out[("o", "r0")]["stars"] == 4821 and out[("o", "r0")]["repo_status"] == "active"


@respx.mock
async def test_graphql_query_names_each_repo_safely(gh):
    route = respx.post(GQL).mock(side_effect=_gql_responder())
    await gh.fetch_repos([("own", 'na"me'), ("o2", "x")], NOW)
    q = json.loads(route.calls[0].request.content)["query"]
    assert 'owner: "own"' in q and 'na\\"me' in q and 'r0: repository' in q and 'r1: repository' in q


@respx.mock
async def test_graphql_partial_not_found(gh):
    errors = [{"type": "NOT_FOUND", "path": ["r1"], "message": "Could not resolve to a Repository"}]
    respx.post(GQL).mock(return_value=httpx.Response(200, json={"data": {"r0": fx("github_graphql_repo.json"), "r1": None},
                                                                "errors": errors}))
    out = await gh.fetch_repos([("o", "ok"), ("o", "gone")], NOW)
    assert out[("o", "gone")] == {"repo_status": "not_found"}
    assert out[("o", "ok")]["stars"] == 4821


@respx.mock
async def test_graphql_repo_that_cannot_be_read_is_an_error_not_a_missing_repo(gh):
    def respond(request):
        q = json.loads(request.content)["query"]
        data = {a: None if name == "flaky" else fx("github_graphql_repo.json")
                for a, name in re.findall(r'(r\d): repository\(owner: "o", name: "(\w+)"\)', q)}
        errors = [{"type": "INTERNAL", "path": [a], "message": "boom"} for a, node in data.items() if node is None]
        return httpx.Response(200, json={"data": data, "errors": errors})
    respx.post(GQL).mock(side_effect=respond)
    respx.get("https://api.github.com/repos/o/flaky").respond(502)
    out = await gh.fetch_repos([("o", "ok"), ("o", "flaky")], NOW)
    assert isinstance(out[("o", "flaky")], ProviderError) and out[("o", "ok")]["stars"] == 4821


@respx.mock
async def test_graphql_rate_limited_error_type(gh):
    respx.post(GQL).respond(200, json={"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]})
    with pytest.raises(RateLimited):
        await gh.fetch_repos([("o", "r")], NOW)


@respx.mock
async def test_graphql_http_rate_limit(gh):
    respx.post(GQL).respond(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1900000000"})
    with pytest.raises(RateLimited) as ei:
        await gh.fetch_repos([("o", "r")], NOW)
    assert ei.value.reset_at == datetime.fromtimestamp(1900000000, tz=timezone.utc)


@respx.mock
async def test_graphql_total_failure_without_data(gh):
    respx.post(GQL).respond(200, json={"errors": [{"message": "Something went wrong"}]})
    respx.get("https://api.github.com/repos/o/r").respond(502)
    with pytest.raises(ProviderError):
        await gh.fetch_repos([("o", "r")], NOW)


@respx.mock
async def test_graphql_server_error_retried_then_raised(gh):
    route = respx.post(GQL).respond(502)
    rest = respx.get("https://api.github.com/repos/o/r").respond(502)
    with pytest.raises(ProviderError):
        await gh.fetch_repos([("o", "r")], NOW)
    assert route.call_count == 6 and rest.call_count == 3  # the batch, its commits alone, then REST


@respx.mock
async def test_dedupes_input_and_empty_input(gh):
    route = respx.post(GQL).mock(side_effect=_gql_responder())
    out = await gh.fetch_repos([("o", "r"), ("o", "r")], NOW)
    assert list(out) == [("o", "r")] and route.call_count == 1
    assert await gh.fetch_repos([], NOW) == {} and route.call_count == 1


# ---------------------------------------------------------------- REST fallback
@respx.mock
async def test_rest_fallback_three_calls_without_token(gh_anon):
    info = respx.get("https://api.github.com/repos/o/r").respond(200, json=fx("github_rest_repo.json"))
    commits = respx.get("https://api.github.com/repos/o/r/commits")
    commits.mock(side_effect=[httpx.Response(200, json=fx("github_rest_commits_recent.json")),
                              httpx.Response(200, json=fx("github_rest_commits_prior.json"))])
    graphql = respx.post(GQL).respond(200, json={})
    out = await gh_anon.fetch_repos([("o", "r")], NOW)
    assert info.call_count == 1 and commits.call_count == 2 and not graphql.called
    recent, prior = (c.request.url.params for c in commits.calls)
    assert recent["per_page"] == "100" and recent["since"] == "2025-06-01T00:00:00Z" and "until" not in recent
    assert prior["since"] == "2024-06-01T00:00:00Z" and prior["until"] == "2025-06-01T00:00:00Z"
    for call in (info.calls[0], *commits.calls):
        assert "authorization" not in call.request.headers
    assert out[("o", "r")]["repo_status"] == "active" and out[("o", "r")]["stars"] == 310


@respx.mock
async def test_rest_404_is_not_found(gh_anon):
    respx.get("https://api.github.com/repos/o/gone").respond(404)
    assert await gh_anon.fetch_repos([("o", "gone")], NOW) == {("o", "gone"): {"repo_status": "not_found"}}


@respx.mock
async def test_rest_empty_repo_409_on_commits(gh_anon):
    respx.get("https://api.github.com/repos/o/r").respond(200, json=fx("github_rest_repo.json"))
    respx.get("https://api.github.com/repos/o/r/commits").respond(409, json={"message": "Git Repository is empty."})
    out = await gh_anon.fetch_repos([("o", "r")], NOW)
    assert out[("o", "r")]["repo_status"] == "active"


@respx.mock
async def test_rest_rate_limit_raises(gh_anon):
    respx.get("https://api.github.com/repos/o/r").respond(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1900000000"})
    with pytest.raises(RateLimited):
        await gh_anon.fetch_repos([("o", "r")], NOW)


# ---------------------------------------------------------------- tree + raw
@respx.mock
async def test_default_tree(gh_anon):
    respx.get("https://api.github.com/repos/o/r").respond(200, json={"default_branch": "trunk"})
    route = respx.get("https://api.github.com/repos/o/r/git/trees/trunk").respond(200, json={
        "sha": "abc", "truncated": False,
        "tree": [{"path": "package.json", "type": "blob"}, {"path": "src", "type": "tree"},
                 {"path": "src/a.py", "type": "blob"}]})
    ref, paths = await gh_anon.get_default_tree("o", "r")
    assert ref == "trunk" and paths == ["package.json", "src/a.py"]
    assert route.calls[0].request.url.params["recursive"] == "1"


@respx.mock
async def test_default_tree_private_or_missing_is_not_found(gh_anon):
    respx.get("https://api.github.com/repos/o/priv").respond(404)
    with pytest.raises(NotFound):
        await gh_anon.get_default_tree("o", "priv")


@respx.mock
async def test_default_tree_missing_branch(gh_anon):
    respx.get("https://api.github.com/repos/o/empty").respond(200, json={"default_branch": None})
    with pytest.raises(NotFound):
        await gh_anon.get_default_tree("o", "empty")


@respx.mock
async def test_default_tree_sends_token(gh):
    r1 = respx.get("https://api.github.com/repos/o/r").respond(200, json={"default_branch": "main"})
    respx.get("https://api.github.com/repos/o/r/git/trees/main").respond(200, json={"tree": []})
    await gh.get_default_tree("o", "r")
    assert r1.calls[0].request.headers["authorization"].startswith("Bearer ")


@respx.mock
async def test_raw_fetch_quotes_path_segments(gh_anon):
    route = respx.get(url__regex=r"https://raw\.githubusercontent\.com/.*").respond(200, text='{"name": "x"}')
    text = await gh_anon.get_raw("o", "r", "main", "dir with space/ü#?/package.json")
    assert text == '{"name": "x"}'
    assert route.calls[0].request.url.raw_path == b"/o/r/main/dir%20with%20space/%C3%BC%23%3F/package.json"


@respx.mock
async def test_raw_fetch_rejects_traversal_and_empty_segments(gh_anon):
    route = respx.get(url__regex=r"https://raw\.githubusercontent\.com/.*").respond(200, text="x")
    for bad in ("../secret", "a/../b", "a//b", "./a", ""):
        with pytest.raises(ProviderError):
            await gh_anon.get_raw("o", "r", "main", bad)
    assert not route.called


@respx.mock
async def test_raw_fetch_size_cap_and_404(gh_anon):
    respx.get("https://raw.githubusercontent.com/o/r/main/big").respond(200, text="x" * 2000)
    with pytest.raises(ResponseTooLarge):
        await gh_anon.get_raw("o", "r", "main", "big", max_bytes=1000)
    respx.get("https://raw.githubusercontent.com/o/r/main/missing").respond(404)
    with pytest.raises(NotFound):
        await gh_anon.get_raw("o", "r", "main", "missing")
