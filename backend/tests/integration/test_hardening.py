"""Hardening added after review: truncated trees, token scope, API docs behind auth."""
from __future__ import annotations

import dataclasses

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.providers.github import GithubProvider
from app.services.providers.http import HttpClient


async def _noop(_s):
    return None


@pytest.fixture
async def http():
    c = HttpClient(sleep=_noop)
    yield c
    await c.aclose()


@respx.mock
async def test_truncated_tree_merges_root_listing(http):
    gh = GithubProvider(http, token="tok")
    respx.get("https://api.github.com/repos/o/r").respond(json={"default_branch": "main"})
    route = respx.get("https://api.github.com/repos/o/r/git/trees/main")
    route.side_effect = [
        httpx.Response(200, json={"truncated": True, "tree": [{"path": "a/package.json", "type": "blob"}]}),
        httpx.Response(200, json={"truncated": False, "tree": [
            {"path": "package.json", "type": "blob"}, {"path": "src", "type": "tree"},
            {"path": "a/package.json", "type": "blob"}]}),
    ]
    ref, paths = await gh.get_default_tree("o", "r")
    assert ref == "main"
    assert paths == ["a/package.json", "package.json"]
    assert route.call_count == 2
    assert route.calls[0].request.url.params.get("recursive") == "1"
    assert "recursive" not in route.calls[1].request.url.params


@respx.mock
async def test_untruncated_tree_single_call(http):
    gh = GithubProvider(http, token="tok")
    respx.get("https://api.github.com/repos/o/r").respond(json={"default_branch": "dev"})
    route = respx.get("https://api.github.com/repos/o/r/git/trees/dev").respond(
        json={"truncated": False, "tree": [{"path": "pyproject.toml", "type": "blob"}]})
    assert await gh.get_default_tree("o", "r") == ("dev", ["pyproject.toml"])
    assert route.call_count == 1


@respx.mock
async def test_token_never_sent_to_raw_host(http):
    gh = GithubProvider(http, token="ghp_secret")
    route = respx.get("https://raw.githubusercontent.com/o/r/main/package.json").respond(text="{}")
    assert await gh.get_raw("o", "r", "main", "package.json") == "{}"
    assert "authorization" not in {k.lower() for k in route.calls[0].request.headers.keys()}


@respx.mock
async def test_token_still_sent_to_api_host(http):
    gh = GithubProvider(http, token="ghp_secret")
    route = respx.get("https://api.github.com/repos/o/r").respond(json={"default_branch": "main"})
    respx.get("https://api.github.com/repos/o/r/git/trees/main").respond(json={"tree": []})
    await gh.get_default_tree("o", "r")
    assert route.calls[0].request.headers.get("authorization") == "Bearer ghp_secret"


@pytest.mark.parametrize("token,expected", [(None, 200), ("s3cret", 404)])
def test_api_docs_hidden_when_api_token_set(settings, providers, token, expected):
    s = dataclasses.replace(settings, api_token=token)
    app = create_app(settings=s, providers=providers, start_background=False)
    with TestClient(app) as c:
        assert c.get("/api/openapi.json").status_code == expected
        assert c.get("/api/docs").status_code == expected


def test_importing_main_creates_no_database(tmp_path):
    import os
    import subprocess
    import sys
    backend = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = dict(os.environ, PYTHONPATH=backend, DATABASE_URL=f"sqlite:///{tmp_path / 'x' / 'g.db'}")
    subprocess.run([sys.executable, "-c", "import app.main; from app.main import create_app"],
                   cwd=tmp_path, env=env, check=True)
    assert not (tmp_path / "x").exists()
    assert not (tmp_path / "data").exists()


# ---- token-less GitHub: per-repo isolation and same-host redirects
from datetime import datetime, timezone  # noqa: E402

from app.services.providers.base import ProviderError, RateLimited  # noqa: E402

_NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)
_REPO = {"archived": False, "disabled": False, "stargazers_count": 5, "pushed_at": "2026-05-01T00:00:00Z",
         "open_issues_count": 3, "default_branch": "main"}


def _ok(owner, name):
    respx.get(f"https://api.github.com/repos/{owner}/{name}").respond(json=_REPO)
    respx.get(f"https://api.github.com/repos/{owner}/{name}/commits").respond(json=[])


@respx.mock
async def test_rest_one_broken_repo_does_not_discard_others(http):
    gh = GithubProvider(http, token=None)
    _ok("a", "one")
    respx.get("https://api.github.com/repos/b/two").respond(451)
    _ok("c", "three")
    out = await gh.fetch_repos([("a", "one"), ("b", "two"), ("c", "three")], _NOW)
    assert out[("a", "one")]["repo_status"] == "active"
    assert isinstance(out[("b", "two")], ProviderError)
    assert out[("c", "three")]["repo_status"] == "active"


@respx.mock
async def test_rest_rate_limit_midway_returns_partial(http):
    gh = GithubProvider(http, token=None)
    _ok("a", "one")
    respx.get("https://api.github.com/repos/b/two").respond(403, headers={"x-ratelimit-remaining": "0"})
    out = await gh.fetch_repos([("a", "one"), ("b", "two"), ("c", "three")], _NOW)
    assert out[("a", "one")]["repo_status"] == "active"
    assert isinstance(out[("b", "two")], RateLimited) and isinstance(out[("c", "three")], RateLimited)


@respx.mock
async def test_renamed_repo_redirect_followed_on_same_host(http):
    gh = GithubProvider(http, token=None)
    respx.get("https://api.github.com/repos/old/name").respond(
        301, headers={"location": "https://api.github.com/repositories/42"})
    respx.get("https://api.github.com/repositories/42").respond(json=_REPO)
    respx.get("https://api.github.com/repos/old/name/commits").respond(
        301, headers={"location": "/repositories/42/commits?per_page=100"})
    respx.get("https://api.github.com/repositories/42/commits").respond(json=[])
    out = await gh.fetch_repos([("old", "name")], _NOW)
    assert out[("old", "name")]["repo_status"] == "active"


@pytest.mark.parametrize("location", [
    "https://pypi.org/pypi/x/json",            # another *allowed* host: still refused
    "https://evil.example/repos/x",            # disallowed host
    "http://api.github.com/repos/x",           # downgrade to http
    "https://api.github.com:8443/repos/x",     # port change
    "https://user@api.github.com/repos/x",     # userinfo
])
@respx.mock
async def test_redirects_off_host_refused(http, location):
    respx.get("https://api.github.com/repos/a/b").respond(302, headers={"location": location})
    with pytest.raises(ProviderError):
        await http.get_json("https://api.github.com/repos/a/b")


@respx.mock
async def test_redirect_loop_capped(http):
    route = respx.get("https://api.github.com/loop").respond(302, headers={"location": "/loop"})
    with pytest.raises(ProviderError):
        await http.get_json("https://api.github.com/loop")
    assert route.call_count == 4  # first request + 3 hops


@respx.mock
async def test_post_redirect_not_followed(http):
    respx.post("https://api.github.com/graphql").respond(307, headers={"location": "/graphql2"})
    with pytest.raises(ProviderError):
        await http.post_json("https://api.github.com/graphql", {"query": "{}"})


@respx.mock
async def test_pypi_canonical_name_redirect(http):
    respx.get("https://pypi.org/pypi/Flask/json").respond(301, headers={"location": "/pypi/flask/json"})
    respx.get("https://pypi.org/pypi/flask/json").respond(json={"info": {"name": "flask"}})
    assert (await http.get_json("https://pypi.org/pypi/Flask/json"))["info"]["name"] == "flask"
