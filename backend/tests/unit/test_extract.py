from __future__ import annotations

import copy
import json
from dataclasses import fields
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.domain import PackageSignals, Vulnerability
from app.services import extract as ex
from app.services.extract import (
    REST_OPEN_ISSUES_NOTE,
    compute_issue_response,
    dependencies_of,
    github_graphql_extract,
    github_repo_fields,
    github_rest_extract,
    npm_extract,
    osv_extract,
    pypi_extract,
)

from ._helpers import NOW

FIX = Path(__file__).resolve().parents[1] / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


REPO_FIELDS = {
    "repo_status", "stars", "last_commit", "commits_last_365d", "commits_prev_365d", "commit_authors_recent",
    "commit_authors_prior", "contributors_count", "open_issues", "open_prs", "closed_issues_last_365d",
    "merged_prs_last_365d", "median_issue_response_days", "bot_commits_recent", "bot_commits_prior",
    "last_human_commit", "recent_authors_sampled", "estimated", "repo_name", "open_items",
}
SIGNAL_FIELDS = {f.name for f in fields(PackageSignals)}


# ============================================================ date parsing
@pytest.mark.parametrize(
    "s,expected",
    [
        ("2021-05-20T12:30:45.123Z", datetime(2021, 5, 20, 12, 30, 45, 123000, tzinfo=timezone.utc)),
        ("2021-05-20T12:30:45Z", datetime(2021, 5, 20, 12, 30, 45, tzinfo=timezone.utc)),
        ("2021-05-20T12:30:45.123456Z", datetime(2021, 5, 20, 12, 30, 45, 123456, tzinfo=timezone.utc)),
        ("2021-05-20T12:30:45.1234567Z", datetime(2021, 5, 20, 12, 30, 45, 123456, tzinfo=timezone.utc)),
        ("2021-05-20T12:30:45.5Z", datetime(2021, 5, 20, 12, 30, 45, 500000, tzinfo=timezone.utc)),
        ("2021-05-20T12:30:45+02:00", datetime(2021, 5, 20, 10, 30, 45, tzinfo=timezone.utc)),
        ("2021-05-20T12:30:45", datetime(2021, 5, 20, 12, 30, 45, tzinfo=timezone.utc)),
        ("2021-05-20", datetime(2021, 5, 20, tzinfo=timezone.utc)),
    ],
)
def test_parse_iso(s, expected):
    assert ex.parse_iso(s) == expected
    assert ex.parse_iso(s).tzinfo is not None


@pytest.mark.parametrize("s", [None, "", "garbage", 123, "2021-13-45T00:00:00Z", {}])
def test_parse_iso_invalid(s):
    assert ex.parse_iso(s) is None


# ================================================================== npm
def test_npm_extract_example():
    doc = load("npm_packument_example.json")
    out = npm_extract(doc, NOW)
    assert out["latest_version"] == "2.0.0"
    assert out["versions"] == ["1.0.0", "1.1.0", "1.2.0", "2.0.0-beta.1", "2.0.0"]
    assert out["dist_tags"] == {"latest": "2.0.0", "next": "2.0.0-beta.1"}
    assert out["release_dates"] == [
        dt("2019-01-10T10:00:00Z"),
        dt("2019-06-01T08:15:00Z"),
        dt("2020-03-15T17:45:10.500Z"),
        dt("2021-05-20T12:30:45.123Z"),
    ]
    assert out["first_release"] == dt("2019-01-10T10:00:00Z")
    assert out["deprecated"] is False and out["deprecation_message"] is None
    assert out["description"] == "A small HTTP client for Node.js and browsers"
    assert out["keywords"] == ["http", "client", "fetch"]
    assert out["license"] == "MIT"
    assert out["repo"] == ("example-org", "example-lib")
    assert out["repo_url"] == "https://github.com/example-org/example-lib"
    assert set(out) - SIGNAL_FIELDS <= {"repo", "versions", "dist_tags"}


def test_npm_release_dates_exclude_created_modified_prerelease_and_unlisted():
    out = npm_extract(load("npm_packument_example.json"), NOW)
    assert dt("2018-12-01T00:00:00Z") not in out["release_dates"]  # 0.9.0 not in versions
    assert dt("2021-02-01T09:00:00Z") not in out["release_dates"]  # prerelease
    assert dt("2026-05-01T00:00:00Z") not in out["release_dates"]  # modified
    assert len(out["release_dates"]) == 4
    assert out["release_dates"] == sorted(out["release_dates"])
    assert all(d.tzinfo is not None for d in out["release_dates"])


def test_npm_first_release_considers_prereleases():
    doc = load("npm_packument_example.json")
    doc["time"]["2.0.0-beta.1"] = "2018-06-01T00:00:00.000Z"
    out = npm_extract(doc, NOW)
    assert out["first_release"] == dt("2018-06-01T00:00:00Z")
    assert len(out["release_dates"]) == 4


def test_npm_deprecated_fixture():
    out = npm_extract(load("npm_packument_deprecated.json"), NOW)
    assert out["deprecated"] is True
    assert out["deprecation_message"] == "Use new-lib instead; old-lib is no longer maintained"
    assert out["keywords"] == ["legacy", "parser", "util"]
    assert out["license"] == "ISC"
    assert out["repo"] == ("old-org", "old-lib")
    assert out["description"] == ""
    assert out["release_dates"] == [dt("2015-01-01T00:00:00Z"), dt("2016-02-03T04:05:06Z")]


def test_npm_deprecation_only_on_latest_version_counts():
    doc = load("npm_packument_deprecated.json")
    doc["dist-tags"]["latest"] = "1.0.0"
    doc["versions"]["1.0.0"]["deprecated"] = ""
    out = npm_extract(doc, NOW)
    assert out["deprecated"] is False and out["deprecation_message"] is None
    # an older deprecated version does not deprecate the package
    doc2 = load("npm_packument_deprecated.json")
    doc2["versions"]["1.1.0"].pop("deprecated")
    doc2["versions"]["1.0.0"]["deprecated"] = "old"
    assert npm_extract(doc2, NOW)["deprecated"] is False


@pytest.mark.parametrize("val", ["", "   ", None, False])
def test_npm_empty_deprecated_not_deprecated(val):
    doc = load("npm_packument_deprecated.json")
    doc["versions"]["1.1.0"]["deprecated"] = val
    out = npm_extract(doc, NOW)
    assert out["deprecated"] is False and out["deprecation_message"] is None


def test_npm_unpublished_raises():
    with pytest.raises(LookupError):
        npm_extract(load("npm_packument_unpublished.json"), NOW)


@pytest.mark.parametrize("doc", [{}, {"versions": {}}, {"name": "x"}, None, [], "str"])
def test_npm_no_versions_raises(doc):
    with pytest.raises(LookupError):
        npm_extract(doc, NOW)  # type: ignore[arg-type]


def test_npm_partial_doc_without_time():
    doc = {"name": "big", "_partial": True, "dist-tags": {"latest": "3.0.0"}, "versions": {"3.0.0": {"version": "3.0.0", "dependencies": {"a": "1"}}}}
    out = npm_extract(doc, NOW)
    assert out["release_dates"] == [] and out["first_release"] is None
    assert out["latest_version"] == "3.0.0" and out["versions"] == ["3.0.0"]
    assert out["keywords"] == [] and out["description"] == "" and out["license"] is None and out["repo"] is None and out["repo_url"] is None


def test_npm_latest_falls_back_to_max_stable():
    doc = {"versions": {"1.0.0": {}, "1.10.0": {}, "1.9.0": {}, "2.0.0-rc.1": {}}, "time": {}}
    out = npm_extract(doc, NOW)
    assert out["latest_version"] == "1.10.0" and out["dist_tags"] == {}


def test_npm_invalid_time_values_and_versions_skipped():
    doc = {
        "dist-tags": {"latest": "1.0.0"},
        "versions": {"1.0.0": {}, "1.1.0": {}, "weird": {}},
        "time": {"created": "2020-01-01T00:00:00.000Z", "1.0.0": "2020-01-02T00:00:00.000Z", "1.1.0": "not a date", "weird": "2020-02-01T00:00:00.000Z"},
    }
    out = npm_extract(doc, NOW)
    assert out["release_dates"] == [dt("2020-01-02T00:00:00Z")]
    assert out["versions"] == ["1.0.0", "1.1.0", "weird"]


@pytest.mark.parametrize(
    "kw,expected",
    [
        (["a", "b"], ["a", "b"]),
        ("a, b c", ["a", "b", "c"]),
        ("a,b", ["a", "b"]),
        ("", []),
        (None, []),
        (["a", 3, None, "b"], ["a", "b"]),
        (42, []),
    ],
)
def test_npm_keywords_tolerant(kw, expected):
    doc = load("npm_packument_example.json")
    doc["keywords"] = kw
    assert npm_extract(doc, NOW)["keywords"] == expected


@pytest.mark.parametrize(
    "lic,expected",
    [("MIT", "MIT"), ({"type": "ISC"}, "ISC"), ({"url": "x"}, None), (None, None), ("", None), ([{"type": "MIT"}], None), (5, None)],
)
def test_npm_license_forms(lic, expected):
    doc = load("npm_packument_example.json")
    doc["license"] = lic
    doc["versions"]["2.0.0"].pop("license", None)
    assert npm_extract(doc, NOW)["license"] == expected


def test_npm_legacy_licenses_array():
    doc = load("npm_packument_example.json")
    doc.pop("license")
    doc["versions"]["2.0.0"].pop("license")
    doc["licenses"] = [{"type": "BSD-3-Clause", "url": "x"}]
    assert npm_extract(doc, NOW)["license"] == "BSD-3-Clause"


@pytest.mark.parametrize(
    "repository,homepage,expected",
    [
        ("github:o/r", None, ("o", "r")),
        ("o/r", None, ("o", "r")),
        ({"type": "git", "url": "git+https://github.com/o/r.git"}, None, ("o", "r")),
        ({"url": "git://github.com/o/r.git", "directory": "packages/x"}, None, ("o", "r")),
        ({"type": "git", "url": "https://gitlab.com/o/r.git"}, "https://github.com/h/p#readme", ("h", "p")),
        (None, "https://github.com/h/p", ("h", "p")),
        ({"url": "git+https://gitlab.com/o/r.git"}, "https://example.org", None),
        (None, None, None),
        ({}, "", None),
        (42, None, None),
        ({"url": 42}, None, None),
        ([{"url": "github:o/r"}], None, None),
    ],
)
def test_npm_repo_resolution(repository, homepage, expected):
    doc = load("npm_packument_example.json")
    doc["repository"] = repository
    doc["homepage"] = homepage
    out = npm_extract(doc, NOW)
    assert out["repo"] == expected
    assert out["repo_url"] == (f"https://github.com/{expected[0]}/{expected[1]}" if expected else None)


def test_dependencies_of():
    doc = load("npm_packument_example.json")
    assert dependencies_of(doc, "2.0.0") == {"left-pad": "^1.3.0", "tslib": "~2.4.0"}
    assert dependencies_of(doc, "1.0.0") == {"left-pad": "^1.1.0"}
    assert dependencies_of(doc, "1.2.0") == {}
    assert dependencies_of(doc, "9.9.9") == {}
    assert dependencies_of({}, "1.0.0") == {}
    assert dependencies_of({"versions": {"1.0.0": {"dependencies": ["not", "a", "dict"]}}}, "1.0.0") == {}
    assert dependencies_of({"versions": {"1.0.0": {"dependencies": {"a": "1", "b": 2, "c": None}}}}, "1.0.0") == {"a": "1"}
    assert "jest" not in dependencies_of(doc, "2.0.0")  # devDependencies never included


def test_npm_extract_does_not_mutate_input():
    doc = load("npm_packument_example.json")
    before = copy.deepcopy(doc)
    npm_extract(doc, NOW)
    assert doc == before


# ================================================================== pypi
def test_pypi_extract_example():
    out = pypi_extract(load("pypi_example.json"), NOW)
    assert out["latest_version"] == "2.1.0"
    assert out["versions"] == ["0.5", "1.0", "1.1", "1.2", "2.0a1", "2.0", "2.1.0"]
    assert out["release_dates"] == [
        dt("2020-01-05T07:59:00.000001Z"),
        dt("2020-09-12T10:00:00Z"),
        dt("2022-06-01T10:00:00Z"),
        dt("2024-11-30T23:59:59.999999Z"),
    ]
    assert out["first_release"] == dt("2020-01-05T07:59:00.000001Z")
    assert out["deprecated"] is False and out.get("deprecation_message") is None
    assert out["description"] == "A friendly HTTP library"
    assert out["keywords"] == ["http", "client", "web", "requests"]
    assert out["repo"] == ("example-org", "example-py")
    assert out["repo_url"] == "https://github.com/example-org/example-py"
    assert out["requires"] == ["urllib3", "charset-normalizer", "typing-extensions", "idna"]
    assert out["license"] == "Apache-2.0"


def test_pypi_first_release_includes_prerelease_but_not_yanked():
    doc = load("pypi_example.json")
    doc["releases"]["2.0a1"][0]["upload_time_iso_8601"] = "2019-01-01T00:00:00Z"
    out = pypi_extract(doc, NOW)
    assert out["first_release"] == dt("2019-01-01T00:00:00Z")
    assert dt("2019-01-01T00:00:00Z") not in out["release_dates"]
    doc["releases"]["1.2"][0]["upload_time_iso_8601"] = "2010-01-01T00:00:00Z"  # yanked
    assert pypi_extract(doc, NOW)["first_release"] == dt("2019-01-01T00:00:00Z")


def test_pypi_all_yanked_or_no_files_excluded_from_dates_not_versions():
    out = pypi_extract(load("pypi_example.json"), NOW)
    assert "1.2" in out["versions"] and "0.5" in out["versions"]
    assert len(out["release_dates"]) == 4


def test_pypi_inactive_classifier_is_deprecated():
    doc = load("pypi_example.json")
    doc["info"]["classifiers"].append("Development Status :: 7 - Inactive")
    out = pypi_extract(doc, NOW)
    assert out["deprecated"] is True
    assert out["deprecation_message"] == "Marked 'Development Status :: 7 - Inactive' on PyPI"


def test_pypi_other_dev_status_not_deprecated():
    doc = load("pypi_example.json")
    doc["info"]["classifiers"] = ["Development Status :: 6 - Mature", "Development Status :: 4 - Beta"]
    assert pypi_extract(doc, NOW)["deprecated"] is False


@pytest.mark.parametrize(
    "kw,expected",
    [
        ("http, client web,requests", ["http", "client", "web", "requests"]),
        ("", []),
        (None, []),
        ("  a  ,, b ", ["a", "b"]),
        (["x", "y"], ["x", "y"]),
        (5, []),
    ],
)
def test_pypi_keywords(kw, expected):
    doc = load("pypi_example.json")
    doc["info"]["keywords"] = kw
    assert pypi_extract(doc, NOW)["keywords"] == expected


@pytest.mark.parametrize("summary,expected", [(None, ""), ("", ""), ("Hello", "Hello")])
def test_pypi_description(summary, expected):
    doc = load("pypi_example.json")
    doc["info"]["summary"] = summary
    assert pypi_extract(doc, NOW)["description"] == expected


@pytest.mark.parametrize(
    "project_urls,home,expected",
    [
        ({"Source": "https://github.com/a/b"}, None, ("a", "b")),
        ({"Repository": "https://github.com/a/b", "Homepage": "https://github.com/x/y"}, None, ("a", "b")),
        ({"Homepage": "https://github.com/x/y", "Code": "https://github.com/a/b"}, None, ("a", "b")),
        ({"GitHub": "https://github.com/a/b.git"}, None, ("a", "b")),
        ({"source": "https://gitlab.com/a/b", "Homepage": "https://github.com/x/y"}, None, ("x", "y")),
        ({"Homepage": "https://github.com/x/y"}, None, ("x", "y")),
        ({"Docs": "https://docs.example.org"}, "https://github.com/h/p", ("h", "p")),
        (None, "https://github.com/h/p/", ("h", "p")),
        ({}, None, None),
        (None, None, None),
        ({"Source": "https://gitlab.com/a/b"}, "https://example.org", None),
        ({"Source": None, "Code": 5}, None, None),
    ],
)
def test_pypi_repo_resolution(project_urls, home, expected):
    doc = load("pypi_example.json")
    doc["info"]["project_urls"] = project_urls
    doc["info"]["home_page"] = home
    out = pypi_extract(doc, NOW)
    assert out["repo"] == expected
    assert out["repo_url"] == (f"https://github.com/{expected[0]}/{expected[1]}" if expected else None)


@pytest.mark.parametrize(
    "requires,expected",
    [
        (None, []),
        ([], []),
        (["Requests >=2"], ["requests"]),
        (["a; extra == 'x'"], []),
        (['a; extra=="x" and python_version>"3"'], []),
        (['a; python_version<"3.8"'], ["a"]),
        (["Foo_Bar.baz>=1"], ["foo-bar-baz"]),
        (["a", "A", "a>=2"], ["a"]),
        (["not a valid !! requirement"], []),
        (["a[extra1,extra2]>=1"], ["a"]),
        (["pkg @ https://example.org/pkg.whl"], ["pkg"]),
    ],
)
def test_pypi_requires(requires, expected):
    doc = load("pypi_example.json")
    doc["info"]["requires_dist"] = requires
    assert pypi_extract(doc, NOW)["requires"] == expected


def test_pypi_fallback_upload_time_and_bad_entries():
    doc = {
        "info": {"version": "1.0"},
        "releases": {
            "1.0": [{"upload_time": "2020-01-01T00:00:00", "yanked": False}, "junk", {"yanked": False}],
            "1.1": [{"upload_time_iso_8601": "bad", "yanked": False}],
            "weird-version": [{"upload_time_iso_8601": "2020-02-01T00:00:00Z", "yanked": False}],
        },
    }
    out = pypi_extract(doc, NOW)
    assert out["release_dates"] == [dt("2020-01-01T00:00:00Z")]
    assert out["versions"] == ["1.0", "1.1", "weird-version"]


def test_pypi_missing_info_and_releases():
    out = pypi_extract({}, NOW)
    assert out["latest_version"] is None and out["versions"] == [] and out["release_dates"] == []
    assert out["first_release"] is None and out["requires"] == [] and out["repo"] is None and out["description"] == ""
    assert out["deprecated"] is False


def test_pypi_extract_does_not_mutate_input():
    doc = load("pypi_example.json")
    before = copy.deepcopy(doc)
    pypi_extract(doc, NOW)
    assert doc == before


def _pypi(description, **info):
    doc = load("pypi_example.json")
    doc["info"].update({"name": "sortedcontainers", "project_urls": None, "home_page": "https://docs.example.org", "description": description, **info})
    return pypi_extract(doc, NOW)["repo"]


@pytest.mark.parametrize("name, link", [
    ("sortedcontainers", "https://github.com/grantjenks/python-sortedcontainers/issues"),
    ("docopt", "http://github.com/docopt/docopt.git"), ("opt-einsum", "https://github.com/dgasmith/opt_einsum."),
    ("cel-python", "https://github.com/cloud-custodian/cel-python/blob/main/README.rst"),
])
def test_pypi_repo_named_in_the_readme(name, link):
    owner, repo = link.split("/")[3:5]
    text = f"Faster than https://github.com/dask/dask. Report bugs at {link} please."
    assert _pypi(text, name=name) == (owner, repo.removesuffix(".git").rstrip("."))


@pytest.mark.parametrize("text", [
    "", None, "Used by https://github.com/dask/dask and https://github.com/angr/angr",
    "https://github.com/a/sortedcontainers and its fork https://github.com/b/sortedcontainers",  # which one?
    "https://gitlab.com/x/sortedcontainers", "https://github.com/sponsors/sortedcontainers",
])
def test_pypi_readme_links_that_prove_nothing(text):
    assert _pypi(text) is None


def test_pypi_metadata_beats_the_readme():
    urls = {"Source": "https://github.com/official/project"}
    assert _pypi("https://github.com/other/sortedcontainers", project_urls=urls) == ("official", "project")


def test_a_funding_page_is_not_the_repository():
    urls = {"Donate": "https://github.com/sponsors/twisted", "Homepage": "https://twisted.org", "Repo": "https://github.com/twisted/twisted"}
    assert _pypi("", name="twisted", project_urls=urls) == ("twisted", "twisted")
    assert _pypi("", name="twisted", project_urls={"Funding": urls["Donate"]}) is None


# ===================================================== github graphql
def test_graphql_not_found():
    assert github_graphql_extract(None, NOW) == {"repo_status": "not_found"}


def test_graphql_full_fixture():
    out = github_graphql_extract(load("github_graphql_repo.json"), NOW)
    assert set(out) == REPO_FIELDS
    assert out["repo_status"] == "active" and out["repo_name"] == "octo/widget" and out["open_items"] is None
    assert out["stars"] == 4821
    assert out["last_commit"] == dt("2026-05-28T10:00:00Z")
    assert out["commits_last_365d"] == 5 and out["commits_prev_365d"] == 2
    assert out["commit_authors_recent"] == {"ada": 2, "bob builder": 1, "carol": 1} and out["bot_commits_recent"] == 1
    assert out["commit_authors_prior"] == {"ada": 1, "carol": 1}
    assert out["contributors_count"] == 93
    assert out["open_issues"] == 1 and out["open_prs"] == 12
    assert out["closed_issues_last_365d"] == 1
    assert out["merged_prs_last_365d"] == 3
    assert out["median_issue_response_days"] == pytest.approx(46.5)


@pytest.mark.parametrize(
    "flags,status",
    [({"isArchived": True}, "archived"), ({"isDisabled": True}, "disabled"), ({"isArchived": True, "isDisabled": True}, "disabled"), ({}, "active")],
)
def test_graphql_status(flags, status):
    node = load("github_graphql_repo.json")
    node.update({"isArchived": False, "isDisabled": False})
    node.update(flags)
    assert github_graphql_extract(node, NOW)["repo_status"] == status


def test_graphql_minimal_node_missing_is_none_not_zero():
    out = github_graphql_extract({"isArchived": False}, NOW)
    assert out["repo_status"] == "active"
    assert out["recent_authors_sampled"] is False and out["estimated"] == []
    for k in REPO_FIELDS - {"repo_status", "recent_authors_sampled", "estimated"}:
        assert out[k] is None, k


def test_graphql_empty_repo_no_default_branch():
    node = load("github_graphql_repo.json")
    node["defaultBranchRef"] = None
    out = github_graphql_extract(node, NOW)
    for k in ("last_commit", "commits_last_365d", "commits_prev_365d", "commit_authors_recent", "commit_authors_prior"):
        assert out[k] is None
    assert out["open_issues"] == 1


def test_graphql_commits_without_a_name_or_account():
    node = load("github_graphql_repo.json")
    node["defaultBranchRef"]["target"]["recentCommits"]["nodes"][3:] = [
        {"committedDate": "2026-03-02T10:00:00Z", "author": {"name": "  ", "user": None}},
        {"committedDate": "2026-02-02T10:00:00Z", "author": None}]
    assert github_graphql_extract(node, NOW)["commit_authors_recent"] == {"ada": 2, "bob builder": 1, "unknown": 2}


def test_graphql_zero_counts_preserved():
    node = load("github_graphql_repo.json")
    node["openIssues"] = {"totalCount": 0}
    node["defaultBranchRef"]["target"]["recentCommits"] = {"totalCount": 0, "nodes": []}
    out = github_graphql_extract(node, NOW)
    assert out["open_issues"] == 0 and out["commits_last_365d"] == 0 and out["commit_authors_recent"] == {}


def test_graphql_merged_prs_window_boundary():
    node = load("github_graphql_repo.json")
    exactly = (NOW - timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ")
    just_before = (NOW - timedelta(days=365, seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    node["mergedPrs"] = {"nodes": [{"mergedAt": exactly}, {"mergedAt": just_before}]}
    assert github_graphql_extract(node, NOW)["merged_prs_last_365d"] == 1
    node["mergedPrs"] = {"nodes": []}
    assert github_graphql_extract(node, NOW)["merged_prs_last_365d"] == 0


def test_graphql_does_not_mutate_input():
    node = load("github_graphql_repo.json")
    before = copy.deepcopy(node)
    github_graphql_extract(node, NOW)
    assert node == before


def test_repo_fields_fragment_documents_aliases():
    frag = github_repo_fields(NOW)
    for alias in ("openIssues:", "openPrs:", "closedIssues:", "mergedPrs:", "mentionable:", "recentCommits:", "priorCommits:", "recentIssues:"):
        assert alias in frag, alias
    assert "isArchived" in frag and "isDisabled" in frag and "stargazerCount" in frag
    assert "2025-06-01T00:00:00Z" in frag and "2024-06-01T00:00:00Z" in frag
    assert frag.count("{") == frag.count("}")


# ========================================================== github rest
def test_rest_extract_fixture():
    out = github_rest_extract(load("github_rest_repo.json"), load("github_rest_commits_recent.json"), load("github_rest_commits_prior.json"), NOW)
    assert set(out) == REPO_FIELDS
    assert out["repo_status"] == "active" and out["stars"] == 310
    assert out["repo_name"] == "example-org/example-lib" and out["open_items"] == 41  # issues and pull requests together
    assert out["commits_last_365d"] == 4 and out["commits_prev_365d"] == 2
    assert out["commit_authors_recent"] == {"ada": 2, "bob builder": 1, "unknown": 1}
    assert out["commit_authors_prior"] == {"carol": 1, "ada": 1}
    assert out["last_commit"] == dt("2026-05-28T10:00:00Z")
    # REST cannot separate issues from PRs, so these stay unknown (never 0)
    for k in ("open_issues", "open_prs", "closed_issues_last_365d", "merged_prs_last_365d", "contributors_count", "median_issue_response_days"):
        assert out[k] is None, k


def test_rest_note_explains_open_issues():
    assert "pull request" in REST_OPEN_ISSUES_NOTE.lower() and "open_issues_count" in REST_OPEN_ISSUES_NOTE


@pytest.mark.parametrize("flags,status", [({"archived": True}, "archived"), ({"disabled": True}, "disabled"), ({"archived": True, "disabled": True}, "disabled"), ({}, "active")])
def test_rest_status(flags, status):
    repo = {"stargazers_count": 1}
    repo.update(flags)
    assert github_rest_extract(repo, [], [], NOW)["repo_status"] == status


def test_rest_empty_windows_are_zero_and_empty_dicts():
    out = github_rest_extract({"stargazers_count": 0}, [], [], NOW)
    assert out["commits_last_365d"] == 0 and out["commits_prev_365d"] == 0
    assert out["commit_authors_recent"] == {} and out["commit_authors_prior"] == {}
    assert out["stars"] == 0 and out["last_commit"] is None


def test_rest_last_commit_falls_back_to_prior_window():
    prior = load("github_rest_commits_prior.json")
    out = github_rest_extract({}, [], prior, NOW)
    assert out["last_commit"] == dt("2025-04-01T10:00:00Z")


def test_rest_author_key_rules_and_missing_dates():
    commits = [
        {"author": {"login": "Ada"}, "commit": {"author": {"name": "x", "date": "2026-01-01T00:00:00Z"}}},
        {"author": None, "commit": {"author": {"name": "  Grace Hopper ", "date": "2026-01-02T00:00:00Z"}}},
        {"author": None, "commit": {"author": {}}},
        {"commit": None},
        {},
    ]
    out = github_rest_extract({}, commits, [], NOW)
    assert out["commit_authors_recent"] == {"Ada": 1, "grace hopper": 1, "unknown": 3}
    assert out["commits_last_365d"] == 5
    assert out["last_commit"] == dt("2026-01-02T00:00:00Z")


# ===================================================== issue response
def issue(created, closed=None, author="u", comments=()):
    return {"createdAt": created, "closedAt": closed, "author": {"login": author} if author else None, "comments": [{"createdAt": c, "author": {"login": a} if a else None} for c, a in comments]}


def D(days):
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_issue_response_none_when_empty():
    assert compute_issue_response([], NOW) is None


def test_issue_response_first_other_author_comment():
    i = issue(D(100), comments=[(D(98), "bot2"), (D(99), "u"), (D(97), "maint")])
    assert compute_issue_response([i], NOW) == pytest.approx(2.0)  # earliest other-author comment (D(98))


def test_issue_response_own_comments_ignored_falls_back_to_closed():
    i = issue(D(100), closed=D(90), comments=[(D(99), "u")])
    assert compute_issue_response([i], NOW) == pytest.approx(10.0)


def test_issue_response_comment_wins_over_close_even_if_later():
    i = issue(D(100), closed=D(98), comments=[(D(95), "maint")])
    assert compute_issue_response([i], NOW) == pytest.approx(5.0)


def test_issue_response_unanswered_only_counts_when_older_than_30_days():
    assert compute_issue_response([issue(D(30))], NOW) is None
    assert compute_issue_response([issue(D(29))], NOW) is None
    assert compute_issue_response([issue(D(31))], NOW) == pytest.approx(31.0)


def test_issue_response_unanswered_closed_by_nobody_ignored_when_recent():
    assert compute_issue_response([issue(D(5), closed=None)], NOW) is None


def test_issue_response_median_even_and_odd():
    a = issue(D(100), comments=[(D(99), "m")])  # 1
    b = issue(D(100), comments=[(D(97), "m")])  # 3
    c = issue(D(100), comments=[(D(90), "m")])  # 10
    assert compute_issue_response([a, b], NOW) == pytest.approx(2.0)
    assert compute_issue_response([a, b, c], NOW) == pytest.approx(3.0)
    assert compute_issue_response([c, a, b], NOW) == pytest.approx(3.0)


def test_issue_response_accepts_graphql_nodes_wrapper():
    i = {"createdAt": D(10), "closedAt": None, "author": {"login": "u"}, "comments": {"nodes": [{"createdAt": D(9), "author": {"login": "m"}}]}}
    assert compute_issue_response([i], NOW) == pytest.approx(1.0)


@pytest.mark.parametrize(
    "bad",
    [
        {"createdAt": "garbage"},
        {"createdAt": None},
        {},
        {"createdAt": D(100), "comments": None, "author": None},
    ],
)
def test_issue_response_tolerates_malformed(bad):
    res = compute_issue_response([bad], NOW)
    assert res is None or res >= 0


def test_issue_response_ghost_author_comment_counts_and_ghost_commenter_on_ghost_issue_does_not():
    i = issue(D(100), author=None, comments=[(D(99), "maint")])
    assert compute_issue_response([i], NOW) == pytest.approx(1.0)
    j = issue(D(100), author=None, comments=[(D(99), None)])
    assert compute_issue_response([j], NOW) == pytest.approx(100.0)


def test_issue_response_never_negative():
    i = issue(D(10), comments=[(D(20), "m")])
    assert compute_issue_response([i], NOW) == 0.0


# ================================================================== osv
def test_osv_extract_fixture():
    v = osv_extract(load("osv_vuln.json"), "npm", "example-lib")
    assert isinstance(v, Vulnerability)
    assert v.id == "GHSA-xxxx-yyyy-zzzz"
    assert v.summary == "Prototype pollution in example-lib"
    assert v.severity == "high"
    assert v.aliases == ["CVE-2024-12345"]
    assert v.fixed_in == "2.9.0"  # smallest fixed event, numeric semver compare (2.9.0 < 2.10.0 < 3.2.1)
    assert v.url == "https://github.com/advisories/GHSA-xxxx-yyyy-zzzz"


def test_osv_fixed_only_for_matching_package():
    doc = load("osv_vuln.json")
    assert osv_extract(doc, "npm", "other-lib").fixed_in == "0.0.1"
    assert osv_extract(doc, "npm", "nope").fixed_in is None
    assert osv_extract(doc, "PyPI", "example-lib").fixed_in is None


@pytest.mark.parametrize(
    "sev,expected",
    [("CRITICAL", "critical"), ("critical", "critical"), ("High", "high"), ("MODERATE", "moderate"), ("MEDIUM", "moderate"), ("medium", "moderate"), ("LOW", "low"), ("low", "low"), ("bogus", "unknown"), ("", "unknown"), (None, "unknown"), (5, "unknown")],
)
def test_osv_severity(sev, expected):
    doc = load("osv_vuln.json")
    doc["database_specific"] = {"severity": sev}
    assert osv_extract(doc, "npm", "example-lib").severity == expected


def test_osv_severity_missing_database_specific():
    doc = load("osv_vuln.json")
    doc.pop("database_specific")
    assert osv_extract(doc, "npm", "example-lib").severity == "unknown"
    doc["database_specific"] = None
    assert osv_extract(doc, "npm", "example-lib").severity == "unknown"


def test_osv_url_fallback():
    doc = load("osv_vuln.json")
    doc["references"] = [{"type": "WEB", "url": "https://x"}]
    assert osv_extract(doc, "npm", "example-lib").url == "https://osv.dev/vulnerability/GHSA-xxxx-yyyy-zzzz"
    doc.pop("references")
    assert osv_extract(doc, "npm", "example-lib").url == "https://osv.dev/vulnerability/GHSA-xxxx-yyyy-zzzz"


def test_osv_minimal_doc():
    v = osv_extract({"id": "PYSEC-1"}, "PyPI", "x")
    assert (v.id, v.summary, v.severity, v.aliases, v.fixed_in) == ("PYSEC-1", "", "unknown", [], None)
    assert v.url == "https://osv.dev/vulnerability/PYSEC-1"


def test_osv_pypi_name_normalisation_and_version_compare():
    doc = {
        "id": "PYSEC-2",
        "affected": [
            {"package": {"ecosystem": "PyPI", "name": "Django_Foo"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "1.10"}]}]},
            {"package": {"ecosystem": "PyPI", "name": "django.foo"}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "1.9"}]}]},
        ],
    }
    assert osv_extract(doc, "PyPI", "django-foo").fixed_in == "1.9"
    assert osv_extract(doc, "pypi", "Django_Foo").fixed_in == "1.9"
    assert osv_extract(doc, "npm", "django-foo").fixed_in is None


def test_osv_no_fixed_events():
    doc = {"id": "X", "affected": [{"package": {"ecosystem": "npm", "name": "a"}, "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"last_affected": "1.0.0"}]}]}]}
    assert osv_extract(doc, "npm", "a").fixed_in is None


def test_osv_tolerates_malformed_affected():
    doc = {"id": "X", "affected": [None, "x", {"package": None}, {"package": {"ecosystem": "npm", "name": "a"}, "ranges": None}, {"package": {"ecosystem": "npm", "name": "a"}, "ranges": [{"events": [{"fixed": "1.2.3"}, "junk"]}]}]}
    assert osv_extract(doc, "npm", "a").fixed_in == "1.2.3"


def test_osv_aliases_are_copied_list_of_str():
    doc = load("osv_vuln.json")
    v = osv_extract(doc, "npm", "example-lib")
    v.aliases.append("mutated")
    assert doc["aliases"] == ["CVE-2024-12345"]
