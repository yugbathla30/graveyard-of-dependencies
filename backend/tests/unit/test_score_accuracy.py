"""Regression tests for dvi-1.1: each one is a way in which dvi-1.0 misjudged real packages."""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.domain import Vulnerability
from app.services.detection.deterioration import detect
from app.services.extract import (compute_issue_response, github_graphql_extract, github_rest_extract,
                                  merge_duplicate_vulns, osv_extract)
from app.services.scoring.dvi import is_finished, is_mature, left_behind, score

from ._helpers import NOW, days_ago, regular, releases, sig


def z(d: float) -> str:
    return days_ago(d).strftime("%Y-%m-%dT%H:%M:%SZ")


def comp(s, key):
    return next(c for c in score(s).components if c.key == key)


def codes(s):
    return {f.code for f in detect(s).findings}


def gql_commit(login, d):
    # GitHub links no user account to commits made by apps, only the name "dependabot[bot]"
    user = None if login.endswith("[bot]") else {"login": login}
    return {"committedDate": z(d), "author": {"name": login, "user": user}}


def gql(recent=(), prior=(), recent_total=None, **extra):
    recent, prior = list(recent), list(prior)
    newest = (recent or prior)[:1]
    node = {"isArchived": False, "defaultBranchRef": {"target": {
        "committedDate": newest[0]["committedDate"] if newest else None,
        "recentCommits": {"totalCount": len(recent) if recent_total is None else recent_total, "nodes": recent},
        "priorCommits": {"totalCount": len(prior), "nodes": prior}}}}
    node.update(extra)
    return github_graphql_extract(node, NOW)


# ---------------------------------------------------------------- bots
def test_bot_commits_do_not_count_as_maintenance():
    data = gql([gql_commit("dependabot[bot]", d) for d in range(1, 61)],
               [gql_commit("human", 400 + d) for d in range(20)])
    assert data["commit_authors_recent"] == {} and data["bot_commits_recent"] == 60
    assert data["commits_last_365d"] == 60  # the raw number is kept as observed
    assert data["last_commit"] == days_ago(1) and data["last_human_commit"] == days_ago(400)
    s = sig(release_dates=regular(12, 30, 500), **data)
    assert comp(s, "commit_activity").score < 35  # was 100
    assert comp(s, "contributor_diversity").score == 0 and "Only bots" in comp(s, "contributor_diversity").evidence[0]
    assert "commit_decline" in codes(s)
    assert "Not counted: 60 commits by bots" in comp(s, "commit_activity").evidence
    decline = next(f for f in detect(s).findings if f.code == "commit_decline")
    assert decline.message == "Commits by people fell from 20 in the earlier 12 months to 0 in the last 12 months."
    assert any("Last commit by a person 400 days ago" in e for e in comp(s, "commit_activity").evidence)


def test_mixed_commits_are_counted_by_the_share_of_people():
    data = gql([gql_commit("ada", 1)] * 10 + [gql_commit("renovate[bot]", 2)] * 30)
    c = comp(sig(**data), "commit_activity")
    assert "40 commits in the last 365 days" in c.evidence and "Not counted: 30 commits by bots" in c.evidence


def test_counts_derived_from_a_sample_say_about():
    recent = [gql_commit("ada", 1)] * 5 + [gql_commit("renovate[bot]", 2)] * 95
    prior = [gql_commit("ada", 400)] * 50 + [gql_commit("renovate[bot]", 401)] * 50
    data = gql(recent, prior, recent_total=1000)
    data["commits_prev_365d"] = 1000
    s = sig(**data)
    assert "Not counted: about 950 commits by bots" in comp(s, "commit_activity").evidence
    decline = next(f for f in detect(s).findings if f.code == "commit_decline")
    assert decline.message == "Commits by people fell from about 500 in the earlier 12 months to about 50 in the last 12 months."


def test_rest_mode_separates_bots_too():
    def rest(login, d):
        return {"author": {"login": login}, "commit": {"author": {"name": login, "date": z(d)}, "committer": {"date": z(d)}}}
    out = github_rest_extract({}, [rest("dependabot[bot]", 3), rest("ada", 9)], [rest("ada", 500)], NOW)
    assert out["commit_authors_recent"] == {"ada": 1} and out["bot_commits_recent"] == 1
    assert out["last_human_commit"] == days_ago(9) and out["recent_authors_sampled"] is False and out["estimated"] == []


def test_rest_full_page_is_reported_as_a_lower_bound():
    page = [{"author": {"login": f"d{i % 5}"}, "commit": {"committer": {"date": z(i / 10)}}} for i in range(100)]
    s = sig(**github_rest_extract({}, page, page, NOW))
    assert s.recent_authors_sampled and "At least 100 commits in the last 365 days" in comp(s, "commit_activity").evidence


def test_bot_replies_are_not_a_response():
    issue = {"createdAt": z(100), "closedAt": None, "author": {"__typename": "User", "login": "u"}, "comments": {"nodes": [
        {"createdAt": z(100), "author": {"__typename": "Bot", "login": "github-actions"}},
        {"createdAt": z(90), "author": {"__typename": "User", "login": "ada"}}]}}
    assert compute_issue_response([issue], NOW) == pytest.approx(10)
    dashboard = {"createdAt": z(600), "closedAt": None, "author": {"__typename": "Bot", "login": "renovate"}, "comments": {"nodes": []}}
    assert compute_issue_response([dashboard], NOW) is None


# ---------------------------------------------------------------- quiet repositories
def test_dead_repository_is_not_shared_by_everyone_who_ever_took_part():
    s = sig(commits_last_365d=0, commit_authors_recent={}, commit_authors_prior={}, contributors_count=300)
    c = comp(s, "contributor_diversity")
    assert c.score == 0 and "shared" not in c.explanation  # was 100, "shared across several contributors"


def test_old_quick_replies_do_not_make_a_dormant_project_responsive():
    old = [{"createdAt": z(3000 + i), "closedAt": z(2999 + i), "author": {"login": "u"}, "comments": {"nodes": []}} for i in range(30)]
    assert compute_issue_response(old, NOW) is None


# ---------------------------------------------------------------- sampled activity
def test_missing_from_a_sample_is_not_missing_from_the_project():
    busy = [gql_commit(f"dev{i % 6}", i / 20) for i in range(100)]
    year_ago = [gql_commit(f"old{i % 3}", 366 + i / 20) for i in range(100)]
    data = gql(busy, year_ago, recent_total=3000)
    assert data["recent_authors_sampled"] is True
    s = sig(**data)
    assert "maintainer_disappearance" not in codes(s)  # it claimed "no commits in the last 12 months"
    c = comp(s, "maintainer_activity")
    assert c.score == 100 and "6 people wrote the newest 100" in " ".join(c.evidence)
    assert "maintainer_disappearance" in codes(sig(**{**data, "recent_authors_sampled": False}))


def test_one_off_contributors_are_not_lost_maintainers():
    prior = {"lead": 60, "second": 20, **{f"driveby{i}": 1 for i in range(20)}}
    c = comp(sig(commit_authors_prior=prior, commit_authors_recent={"lead": 50, "second": 10}), "maintainer_activity")
    assert c.score == pytest.approx(60 + 40 * 0.6)  # 80% of the commits; counting heads gave 2 of 22 -> 19
    left = comp(sig(commit_authors_prior=prior, commit_authors_recent={"driveby1": 3}), "maintainer_activity")
    assert left.score < 15  # the people who did the work are gone


# ---------------------------------------------------------------- pull requests and issues
def merged_nodes(n, per_day, merged_age=0.0):
    return [{"mergedAt": z(i / per_day + merged_age), "updatedAt": z(i / per_day)} for i in range(n)]


def test_merged_pull_requests_beyond_one_page_are_estimated():
    data = gql(mergedPrs={"totalCount": 9000, "nodes": merged_nodes(100, 4)}, openPrs={"totalCount": 300})
    assert data["merged_prs_last_365d"] == pytest.approx(4 * 365, rel=0.05)  # was capped at 50
    assert "merged_prs_last_365d" in data["estimated"]
    s = sig(**data)
    assert "community_backlog" not in codes(s)  # was "only 50 were merged"
    assert any(e.startswith("About 1") for e in comp(s, "responsiveness").evidence)


def test_merged_pull_requests_are_exact_when_the_sample_covers_the_year():
    data = gql(mergedPrs={"totalCount": 500, "nodes": merged_nodes(100, 0.25)})  # reaches back 400 days
    assert data["merged_prs_last_365d"] == 92 and data["estimated"] == []
    few = gql(mergedPrs={"totalCount": 3, "nodes": merged_nodes(3, 1)})
    assert few["merged_prs_last_365d"] == 3 and few["estimated"] == []


def test_old_pull_requests_touched_today_are_not_merges():
    touched = [{"mergedAt": z(900), "updatedAt": z(0.01)}] * 100  # a bot relabelled old pull requests
    assert gql(mergedPrs={"totalCount": 5000, "nodes": touched})["merged_prs_last_365d"] == 0


def test_closed_issues_counts_closing_not_updating():
    nodes = [{"closedAt": z(30)}] * 72 + [{"closedAt": z(800)}] * 12  # 12 old issues got a new comment
    data = gql(closedIssues={"totalCount": 84, "nodes": nodes})
    assert data["closed_issues_last_365d"] == 72 and data["estimated"] == []
    big = gql(closedIssues={"totalCount": 1000, "nodes": [{"closedAt": z(1)}] * 80 + [{"closedAt": z(800)}] * 20})
    assert big["closed_issues_last_365d"] == 800 and big["estimated"] == ["closed_issues_last_365d"]


# ---------------------------------------------------------------- release rhythm
def test_bursty_release_history_is_not_a_drought():
    rd = releases([1, 2, 3, 1, 2] * 10 + [200, 2, 220, 1, 210, 3, 190], 230)
    s = sig(release_dates=rd)
    assert comp(s, "release_freshness").score == 100 and "release_drought" not in codes(s)
    assert "release_drought" in codes(sig(release_dates=[d - timedelta(days=1500) for d in rd]))


# ---------------------------------------------------------------- finished packages
def tiny(**kw):
    base = dict(latest_version="1.4.0", release_dates=regular(7, 250, 3700), repo_status="active", vulns_checked=True,
                commits_last_365d=0, commit_authors_recent={}, commit_authors_prior={"isaacs": 1}, last_commit=days_ago(400),
                open_issues=2, open_prs=3, closed_issues_last_365d=0, merged_prs_last_365d=0)
    base.update(kw)
    return sig(**base)


def test_small_finished_library_is_not_critical():
    s = tiny()
    assert is_finished(s) and score(s).classification == "stable"  # `once` was "critical", next to abandoned packages
    assert comp(s, "responsiveness").score is None  # five open items are not a habit of ignoring people
    assert any("finished library" in e for e in comp(s, "release_freshness").evidence)


@pytest.mark.parametrize("change", [
    {"release_dates": regular(1, 1, 4000)},                                          # unpipe: one release, ever
    {"latest_version": "0.1.4"},                                                     # imurmurhash
    {"release_dates": regular(4, 60, 580), "open_issues": 1, "open_prs": 0},         # es-errors: young, but nobody complains
    {"open_issues": None, "open_prs": None, "open_items": 30},                       # without a token GitHub gives one number
    {"open_issues": None, "open_prs": None},                                         # not known, and old enough to be trusted
])
def test_what_counts_as_finished(change):
    assert is_finished(tiny(**change)) and score(tiny(**change)).dvi >= 50


@pytest.mark.parametrize("change", [
    {"open_issues": 31}, {"open_issues": 20, "open_prs": 11}, {"deprecated": True},
    {"open_issues": None, "open_prs": None, "open_items": 31},
    {"repo_status": "archived"}, {"repo_status": "not_found"}, {"repo_status": None},
    {"release_dates": regular(7, 30, 500)},                                          # not two years old
    {"release_dates": regular(4, 60, 600), "open_issues": 9, "open_prs": 0},         # young, and people are waiting
    {"release_dates": regular(20, 5, 800)}, {"release_dates": regular(51, 30, 900)},  # a product, not a small library
    {"release_dates": regular(4, 60, 600), "open_issues": None, "open_prs": None},
    {"vulnerabilities": [Vulnerability("GHSA-1", severity="low")]},
])
def test_what_rules_out_finished(change):
    assert not is_finished(tiny(**change))


# ---------------------------------------------------------------- quiet or abandoned?
def framework(waiting, **kw):
    """enzyme, karma, react-scripts: many releases, nothing for years, and a growing pile of open issues."""
    base = dict(release_dates=regular(45, 40, 2500), open_issues=waiting - 5, open_prs=5)
    base.update(kw)
    return tiny(**base)


def test_age_does_not_excuse_a_pile_of_open_issues():
    quiet, waiting, abandoned = (score(framework(n)).dvi for n in (31, 90, 400))
    assert quiet >= 40 > waiting > abandoned and score(framework(400)).classification == "critical"
    for n, note in ((90, "floored at 20"), (400, "the usual floor of 40 does not apply")):
        last = comp(framework(n, last_commit=days_ago(1400)), "commit_activity").evidence[-1]
        assert f"{n} issues and pull requests are waiting while nobody works on it" in last and note in last
    # the same pile without a token, where GitHub gives a single number
    assert score(framework(400, open_issues=None, open_prs=None, open_items=400)).classification == "critical"


@pytest.mark.parametrize("alive", [
    {"release_dates": regular(45, 40, 300)},
    {"commits_last_365d": 30, "commit_authors_recent": {"ann": 30}, "last_commit": days_ago(9)},
])
def test_a_big_backlog_alone_is_not_abandonment(alive):
    assert is_mature(framework(400, **alive))
    evidence = [e for c in score(framework(400, **alive)).components for e in c.evidence]
    assert not any("are waiting while nobody works on it" in e for e in evidence)


# ---------------------------------------------------------------- left behind in a busy repository
def busy(name, repo, idle, n=30, every=20, **kw):
    people = {f"dev{i}": 12 for i in range(8)}
    base = dict(name=name, repo_url=f"https://github.com/{repo}", repo_status="active", release_dates=regular(n, every, idle), vulns_checked=True,
                commits_last_365d=700, commits_prev_365d=700, commit_authors_recent=people, commit_authors_prior=people, last_commit=days_ago(1))
    base.update(kw)
    return sig(**base)


def test_a_busy_repository_does_not_vouch_for_a_package_it_no_longer_releases():
    s = busy("babel-core", "babel/babel", 3100)
    h = score(s)
    assert left_behind(s) == 3100 and h.dvi == 49 and h.classification == "at_risk"  # was 88, "healthy"
    assert h.caps == ["Score limited to at most 49 because the repository is active, but this package has had no release from it for 8.5 years. "
                      "It may have been replaced."]


@pytest.mark.parametrize("s", [
    busy("@babel/core", "babel/babel", 40),
    busy("httpx", "encode/httpx", 800),                                              # its own repository: slow, not replaced
    busy("python-dateutil", "dateutil/dateutil", 1000),
    busy("@protobufjs/float", "protobufjs/protobuf.js", 3000, n=3),                  # hardly ever needed a release
    busy("yearly", "corp/monorepo", 800, n=11, every=365),                           # used to release once a year
    busy("@types/ms", "DefinitelyTyped/DefinitelyTyped", 1200),                      # npm marks obsolete stubs itself
    busy("types-toml", "python/typeshed", 1000),
    busy("quiet", "corp/monorepo", 3000, commits_last_365d=20),
    busy("robots", "corp/monorepo", 3000, commit_authors_recent={"ann": 1}, bot_commits_recent=99),
    busy("gone", "corp/monorepo", 3000, repo_status="archived"),
])
def test_who_is_not_left_behind(s):
    assert left_behind(s) is None


def test_a_renamed_repository_tells_that_the_package_was_replaced():
    assert left_behind(busy("PyPDF2", "py-pdf/PyPDF2", 1400)) is None
    assert left_behind(busy("PyPDF2", "py-pdf/PyPDF2", 1400, repo_name="py-pdf/pypdf")) == 1400
    assert left_behind(busy("typing", "python/typing", 1500)) == 1500  # after four years even its own repository does not count


# ---------------------------------------------------------------- the repository is gone
def test_a_deleted_repository_and_no_release_for_years_is_enough_to_judge():
    s = sig(repo_status="not_found", release_dates=regular(20, 30, 1500), vulns_checked=True)
    h = score(s)
    assert (h.dvi, h.classification) == (49, "at_risk") and "no longer exists" in h.caps[0]  # was "insufficient_data"
    s.release_dates = regular(20, 30, 60)  # released lately: probably just an outdated link
    assert score(s).classification == "insufficient_data" and not score(s).caps


# ---------------------------------------------------------------- a stray fix is not a maintainer
def test_two_drive_by_commits_do_not_make_active_maintainers():
    stray = comp(sig(commit_authors_prior={}, commit_authors_recent={"ann": 1, "bob": 1}), "maintainer_activity")
    real = comp(sig(commit_authors_prior={}, commit_authors_recent={"ann": 9, "bob": 5}), "maintainer_activity")
    assert stray.score < 35 and real.score == 80 and "2 contributors made 2 commits" in stray.evidence[0]


def test_registry_data_alone_never_gets_a_health_label():
    # `nose` (last release 2015) was "stable 71" because no repository was found to say otherwise.
    s = sig(first_release=days_ago(5000), release_dates=regular(13, 100, 4200), vulns_checked=True)
    assert score(s).classification == "insufficient_data"
    s.commits_last_365d = 0
    assert score(s).classification != "insufficient_data"


# ---------------------------------------------------------------- vulnerabilities
def healthy(**kw):
    base = dict(release_dates=regular(20, 30, 10), first_release=days_ago(2000), commits_last_365d=100, last_commit=days_ago(1),
                commit_authors_recent={c: 20 for c in "abcdefgh"}, commit_authors_prior={c: 20 for c in "abcdefgh"},
                median_issue_response_days=1, repo_status="active", vulns_checked=True)
    base.update(kw)
    return sig(**base)


GHSA = Vulnerability("GHSA-x", "leak", "high", ["CVE-1", "PYSEC-1"], "2.20.0", "https://a")
PYSEC = Vulnerability("PYSEC-1", "", "unknown", ["CVE-1", "GHSA-x"], "2.20.0", "https://b")


@pytest.mark.parametrize("found", [[GHSA, PYSEC], [PYSEC, GHSA]])
def test_one_flaw_published_twice_counts_once(found):
    merged = merge_duplicate_vulns(found)
    assert [v.id for v in merged] == ["GHSA-x"] and merged[0].severity == "high" and merged[0].fixed_in == "2.20.0"
    assert merged[0].aliases == ["CVE-1", "PYSEC-1"] and merged[0].summary == "leak"


def test_merge_links_through_a_shared_alias_and_keeps_others():
    a, b = Vulnerability("PYSEC-1", aliases=["CVE-1"]), Vulnerability("GHSA-x", aliases=["CVE-1"], fixed_in="2")
    c = Vulnerability("GHSA-z", aliases=["CVE-2"])
    assert [v.id for v in merge_duplicate_vulns([a, c, b])] == ["GHSA-x", "GHSA-z"]
    assert merge_duplicate_vulns([]) == []


def osv(ranges, eco="npm", **kw):
    return {"id": "GHSA-1", "affected": [{"package": {"name": "p", "ecosystem": eco}, "ranges": ranges}], **kw}


def rng(fixed, type_="SEMVER"):
    return {"type": type_, "events": [{"introduced": "0"}, {"fixed": fixed}]}


@pytest.mark.parametrize("version,expected", [("4.17.0", "4.17.3"), ("5.0.0", "5.0.1"), ("6.0.0", None), (None, "4.17.3")])
def test_fix_matches_the_release_line_in_use(version, expected):
    assert osv_extract(osv([rng("5.0.1"), rng("4.17.3")]), "npm", "p", version).fixed_in == expected


def test_commit_hash_is_not_a_fixed_version():
    sha = "c45d7c49ea75133e52ab22a8e9e13173938e36ff"
    assert osv_extract(osv([rng(sha, "GIT")], "PyPI"), "pypi", "p").fixed_in is None
    assert osv_extract(osv([rng(sha, "GIT"), rng("2.20.0", "ECOSYSTEM")], "PyPI"), "pypi", "p", "2.0").fixed_in == "2.20.0"


def test_severity_from_cvss_when_there_is_no_label():
    v = osv([], severity=[{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}])
    assert osv_extract(v, "npm", "p").severity == "critical"
    assert osv_extract({**v, "database_specific": {"severity": "LOW"}}, "npm", "p").severity == "low"  # the label wins


def test_malicious_package_is_never_healthy():
    bad = osv_extract({"id": "MAL-2024-1", "summary": "Malicious code in p"}, "npm", "p")
    assert bad.severity == "critical"
    res = score(healthy(vulnerabilities=[bad]))
    assert res.dvi == 5 and res.classification == "dormant" and "malicious" in res.caps[0]  # was 83, healthy
    unseen = score(sig(vulnerabilities=[bad], vulns_checked=True))
    assert unseen.classification == "dormant"  # certain, whatever else is unknown


@pytest.mark.parametrize("severity,dvi,label", [("critical", 59, "at_risk"), ("high", 79, "stable")])
def test_serious_vulnerability_limits_the_score(severity, dvi, label):
    assert score(healthy()).dvi >= 95
    res = score(healthy(vulnerabilities=[Vulnerability("GHSA-1", severity=severity, fixed_in="9")]))
    assert (res.dvi, res.classification) == (dvi, label) and severity in res.caps[0]
    assert score(healthy(vulnerabilities=[Vulnerability("GHSA-1", severity="moderate", fixed_in="9")])).caps == []


def test_vulnerability_limit_never_raises_a_score():
    res = score(sig(commits_last_365d=0, vulns_checked=True, vulnerabilities=[Vulnerability("GHSA-1", severity="critical")]))
    assert res.dvi < 59 and res.caps == []
