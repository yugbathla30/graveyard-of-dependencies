from __future__ import annotations

import copy

import pytest

from app.domain import DeteriorationResult
from app.services.detection.deterioration import detect

from ._helpers import NOW, days_ago, regular, releases, sig

FORBIDDEN = ("probab", "likel", "%", "will be abandoned")


def codes(res: DeteriorationResult):
    return [f.code for f in res.findings]


def finding(res, code):
    return next(f for f in res.findings if f.code == code)


def with_data(**kw):
    """signals with enough data that level is not 'unknown'"""
    kw.setdefault("commits_last_365d", 50)
    return sig(**kw)


# ------------------------------------------------------------------- unknown
def test_unknown_when_no_activity_data():
    res = detect(sig())
    assert res.level == "unknown" and res.findings == []


def test_unknown_requires_all_three_missing():
    assert detect(sig(commits_last_365d=0)).level != "unknown"
    assert detect(sig(last_commit=days_ago(3))).level != "unknown"
    assert detect(sig(release_dates=[days_ago(3)])).level != "unknown"


def test_unknown_still_lists_abandonment_evidence():
    res = detect(sig(deprecated=True, deprecation_message="moved"))
    assert res.level == "unknown"
    assert [e.code for e in res.abandonment_evidence] == ["deprecated"]


def test_level_none_for_healthy_activity():
    res = detect(with_data(release_dates=regular(10, 30, 10)))
    assert res.level == "none" and res.findings == [] and res.abandonment_evidence == []


# ------------------------------------------------------------ release_drought
@pytest.mark.parametrize(
    "gap,sev",
    [(100, None), (180, None), (181, 2), (300, 2), (365, 2), (366, 3), (500, 3)],
)
def test_release_drought_monthly_cadence(gap, sev):
    res = detect(with_data(release_dates=regular(6, 30, gap)))
    if sev is None:
        assert "release_drought" not in codes(res)
    else:
        assert finding(res, "release_drought").severity == sev


@pytest.mark.parametrize("gap,sev", [(250, None), (300, None), (301, 2), (600, 2), (601, 3)])
def test_release_drought_hundred_day_cadence(gap, sev):
    # baseline 100: sev2 needs recent > 300 (and gap > 180); sev3 needs gap > 600 and > 365
    res = detect(with_data(release_dates=regular(6, 100, gap)))
    if sev is None:
        assert "release_drought" not in codes(res)
    else:
        assert finding(res, "release_drought").severity == sev


def test_release_drought_baseline_floor_14_days():
    # 3-day cadence -> baseline floor 14: gap 200 > 3*14 and > 180 -> sev 2; 150 -> nothing
    assert finding(detect(with_data(release_dates=regular(8, 3, 200))), "release_drought").severity == 2
    assert "release_drought" not in codes(detect(with_data(release_dates=regular(8, 3, 150))))


def test_release_drought_needs_five_releases():
    assert "release_drought" not in codes(detect(with_data(release_dates=regular(4, 30, 2000))))
    assert "release_drought" in codes(detect(with_data(release_dates=regular(5, 30, 2000))))


def test_release_drought_uses_historical_median_excluding_last_two_intervals():
    # intervals 30,30,30,200,200 ; baseline from [30,30,30] -> 30 ; gap 190 -> recent = max(200,190) > 90, gap > 180
    res = detect(with_data(release_dates=releases([30, 30, 30, 200, 200], 190)))
    assert finding(res, "release_drought").severity == 2
    # small current gap: slowdown alone (no ongoing drought) is not flagged
    assert "release_drought" not in codes(detect(with_data(release_dates=releases([30, 30, 30, 200, 200], 10))))


def test_release_drought_order_independent():
    rd = regular(8, 30, 400)
    import random

    shuffled = rd[:]
    random.Random(1).shuffle(shuffled)
    assert detect(with_data(release_dates=rd)) == detect(with_data(release_dates=shuffled))


def test_release_drought_message_has_numbers_and_no_prediction():
    f = finding(detect(with_data(release_dates=regular(6, 30, 400))), "release_drought")
    assert "400" in f.message and "30" in f.message


# ------------------------------------------------------------- commit_decline
@pytest.mark.parametrize(
    "prev,cur,sev",
    [(10, 0, 3), (100, 0, 3), (10, 2, 2), (10, 3, None), (100, 29, 2), (100, 30, None), (9, 0, None), (0, 0, None), (50, 50, None), (50, 200, None)],
)
def test_commit_decline(prev, cur, sev):
    res = detect(sig(commits_prev_365d=prev, commits_last_365d=cur))
    if sev is None:
        assert "commit_decline" not in codes(res)
    else:
        assert finding(res, "commit_decline").severity == sev


@pytest.mark.parametrize("prev,cur", [(None, 0), (50, None), (None, None)])
def test_commit_decline_requires_both(prev, cur):
    assert "commit_decline" not in codes(detect(sig(commits_prev_365d=prev, commits_last_365d=cur, last_commit=days_ago(5))))


def test_commit_decline_message():
    f = finding(detect(sig(commits_prev_365d=100, commits_last_365d=20)), "commit_decline")
    assert "100" in f.message and "20" in f.message


# ------------------------------------------------ maintainer_disappearance
def test_maintainer_disappearance_message_counts_only():
    prior = {"alice": 10, "bob": 6, "carol": 5, "dave": 4}
    res = detect(sig(commit_authors_prior=prior, commit_authors_recent={"alice": 1}, commits_last_365d=1))
    f = finding(res, "maintainer_disappearance")
    assert f.severity == 2
    assert f.message == "2 of 3 previously core contributors have no commits in the last 12 months"
    for n in ("alice", "bob", "carol", "dave"):
        assert n not in f.message


@pytest.mark.parametrize(
    "prior,recent,fires",
    [
        ({"a": 10, "b": 6, "c": 5}, {"a": 1, "b": 1}, False),  # 1 of 3
        ({"a": 10, "b": 6}, {"a": 1}, True),  # 1 of 2 == 0.5
        ({"a": 10, "b": 6}, {}, True),
        ({"a": 10, "b": 6}, None, True),
        ({"a": 10, "b": 6}, {"a": 0, "b": 0}, True),
        ({"a": 4, "b": 4}, {}, False),  # nobody is core (<5 commits)
        ({"a": 5}, {}, True),
        ({"a": 5}, {"z": 100}, True),
        ({}, {}, False),
        (None, {}, False),
        (None, None, False),
        ({"a": 10, "b": 10}, {"a": 1, "b": 1}, False),
    ],
)
def test_maintainer_disappearance(prior, recent, fires):
    res = detect(sig(commit_authors_prior=prior, commit_authors_recent=recent, commits_last_365d=5))
    assert ("maintainer_disappearance" in codes(res)) is fires


# ------------------------------------------------- contributor_concentration
@pytest.mark.parametrize(
    "recent,sev",
    [
        ({"a": 9, "b": 1}, 1),
        ({"a": 10}, 1),
        ({"a": 100}, 1),
        ({"a": 89, "b": 11}, None),
        ({"a": 8, "b": 1}, None),  # total 9
        ({"a": 5, "b": 5}, None),
        ({"a": 18, "b": 1, "c": 1}, 1),
        ({}, None),
    ],
)
def test_concentration_base(recent, sev):
    res = detect(sig(commit_authors_recent=recent, commits_last_365d=sum(recent.values())))
    if sev is None:
        assert "contributor_concentration" not in codes(res)
    else:
        assert finding(res, "contributor_concentration").severity == sev


@pytest.mark.parametrize(
    "prior,sev",
    [
        ({"a": 5, "b": 5}, 2),  # 0.5 -> 0.9 : +0.4
        ({"a": 7, "b": 3}, 2),  # exactly +0.2
        ({"a": 75, "b": 25}, 1),  # +0.15
        ({"a": 9, "b": 1}, 1),  # no change
        ({"a": 4, "b": 4}, 1),  # prior total 8 < 10
        (None, 1),
        ({}, 1),
    ],
)
def test_concentration_bump(prior, sev):
    res = detect(sig(commit_authors_recent={"a": 9, "b": 1}, commit_authors_prior=prior, commits_last_365d=10))
    assert finding(res, "contributor_concentration").severity == sev


def test_concentration_bump_capped_at_two():
    res = detect(sig(commit_authors_recent={"a": 100}, commit_authors_prior={k: 1 for k in "abcdefghij"}, commits_last_365d=100))
    assert finding(res, "contributor_concentration").severity == 2


# ------------------------------------------------------- community_backlog
@pytest.mark.parametrize(
    "open_prs,merged,fires",
    [(10, 1, True), (10, 2, False), (10, 0, True), (9, 0, False), (50, 9, True), (50, 10, False), (10, None, False), (None, 0, False), (0, 0, False)],
)
def test_community_backlog(open_prs, merged, fires):
    res = detect(sig(open_prs=open_prs, merged_prs_last_365d=merged, commits_last_365d=5))
    assert ("community_backlog" in codes(res)) is fires
    if fires:
        assert finding(res, "community_backlog").severity == 1


@pytest.mark.parametrize("d,fires", [(60, False), (60.01, True), (200, True), (0, False), (None, False)])
def test_slow_response(d, fires):
    res = detect(sig(median_issue_response_days=d, commits_last_365d=5))
    assert ("slow_response" in codes(res)) is fires
    if fires:
        assert finding(res, "slow_response").severity == 1
        assert "60" in finding(res, "slow_response").message or "day" in finding(res, "slow_response").message


# ------------------------------------------------------ abandonment evidence
def test_deprecated_evidence_with_message():
    res = detect(with_data(deprecated=True, deprecation_message="Use new-lib instead"))
    e = res.abandonment_evidence
    assert [(x.code, x.severity) for x in e] == [("deprecated", 3)]
    assert "Use new-lib instead" in e[0].message


def test_deprecated_without_message():
    e = detect(with_data(deprecated=True)).abandonment_evidence
    assert e[0].code == "deprecated" and e[0].message


@pytest.mark.parametrize("st,code,sev", [("archived", "archived", 3), ("disabled", "disabled", 3), ("not_found", "repo_unavailable", 1)])
def test_repo_status_evidence(st, code, sev):
    e = detect(with_data(repo_status=st)).abandonment_evidence
    assert [(x.code, x.severity) for x in e] == [(code, sev)]


def test_repo_unavailable_wording():
    msg = detect(with_data(repo_status="not_found")).abandonment_evidence[0].message.lower()
    assert "renamed" in msg and "private" in msg and "deleted" in msg


def test_active_repo_has_no_evidence():
    assert detect(with_data(repo_status="active")).abandonment_evidence == []


def test_deprecated_and_archived_both():
    e = detect(with_data(deprecated=True, repo_status="archived")).abandonment_evidence
    assert [x.code for x in e] == ["deprecated", "archived"]


# ------------------------------------------------------------------- levels
def test_level_low_moderate_high():
    # 1 finding sev1 -> low
    assert detect(sig(commits_last_365d=5, median_issue_response_days=100)).level == "low"
    # sev 2 -> low
    assert detect(sig(commits_prev_365d=100, commits_last_365d=20)).level == "low"
    # sev 3 -> moderate
    assert detect(sig(commits_prev_365d=100, commits_last_365d=0)).level == "moderate"
    # 3 + 1 = 4 -> moderate
    assert detect(sig(commits_prev_365d=100, commits_last_365d=0, median_issue_response_days=100)).level == "moderate"
    # 3 + 2 = 5 -> high
    r = detect(sig(commits_prev_365d=100, commits_last_365d=0, commit_authors_prior={"a": 9}, commit_authors_recent={}))
    assert sum(f.severity for f in r.findings) == 5 and r.level == "high"


def test_abandonment_evidence_counts_toward_level():
    # (our reading) deprecated alone is 3 => moderate; deprecated + archived => 6 => high
    assert detect(with_data(deprecated=True)).level == "moderate"
    assert detect(with_data(deprecated=True, repo_status="archived")).level == "high"
    assert detect(with_data(repo_status="not_found")).level == "low"


def test_finding_order_is_stable():
    res = detect(
        sig(
            release_dates=regular(6, 30, 400),
            commits_prev_365d=100,
            commits_last_365d=0,
            commit_authors_prior={"a": 10, "b": 10},
            commit_authors_recent={},
            open_prs=10,
            merged_prs_last_365d=0,
            median_issue_response_days=100,
        )
    )
    assert codes(res) == ["release_drought", "commit_decline", "maintainer_disappearance", "community_backlog", "slow_response"]
    assert res.level == "high"


# ------------------------------------------------------------ language / purity
def test_no_probability_language_anywhere():
    res = detect(
        sig(
            release_dates=regular(6, 30, 800),
            commits_prev_365d=100,
            commits_last_365d=0,
            commit_authors_prior={"a": 10, "b": 10},
            commit_authors_recent={"c": 50},
            open_prs=20,
            merged_prs_last_365d=0,
            median_issue_response_days=300,
            deprecated=True,
            deprecation_message="gone",
            repo_status="archived",
        )
    )
    for f in res.findings + res.abandonment_evidence:
        low = f.message.lower()
        assert f.message.strip() and not any(w in low for w in FORBIDDEN), f.message
        assert 1 <= f.severity <= 3


def test_pure_and_deterministic():
    s = sig(release_dates=regular(6, 30, 400), commits_last_365d=1, commits_prev_365d=50)
    before = copy.deepcopy(s)
    assert detect(s) == detect(s)
    assert s == before
