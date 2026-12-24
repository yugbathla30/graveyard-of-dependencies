from __future__ import annotations

import copy
import dataclasses
import random
from datetime import timedelta

import pytest

from app.domain import MODEL_VERSION, ComponentScore, HealthResult, Vulnerability
from app.services.scoring.dvi import DEFAULT_WEIGHTS, classify, interp, is_mature, score

from ._helpers import NOW, days_ago, regular, releases, sig

KEYS = list(DEFAULT_WEIGHTS)


def comp(res: HealthResult, key: str) -> ComponentScore:
    return next(c for c in res.components if c.key == key)


def s_of(key, **kw):
    return comp(score(sig(**kw)), key).score


def mature_kw(**extra):
    kw = dict(first_release=days_ago(2000), release_dates=regular(12, 30, 3000))
    kw.update(extra)
    return kw


def healthy():
    return sig(
        latest_version="3.0.0",
        release_dates=regular(24, 30, 10),
        first_release=days_ago(800),
        commits_last_365d=200,
        commits_prev_365d=180,
        last_commit=days_ago(5),
        commit_authors_recent={f"u{i}": 20 for i in range(10)},
        commit_authors_prior={f"u{i}": 18 for i in range(10)},
        contributors_count=40,
        open_issues=5,
        open_prs=5,
        closed_issues_last_365d=100,
        merged_prs_last_365d=80,
        median_issue_response_days=1.0,
        vulns_checked=True,
        repo_status="active",
    )


# ------------------------------------------------------------------- weights
def test_default_weights_exact():
    assert DEFAULT_WEIGHTS == {
        "release_freshness": 0.20,
        "commit_activity": 0.15,
        "contributor_diversity": 0.15,
        "responsiveness": 0.15,
        "maintainer_activity": 0.15,
        "security": 0.15,
        "repository_status": 0.05,
    }
    assert sum(DEFAULT_WEIGHTS.values()) == pytest.approx(1.0)


# --------------------------------------------------------------------- interp
PTS = [(0, 100), (1.5, 100), (4, 40), (10, 10)]


@pytest.mark.parametrize(
    "x,y",
    [(-5, 100), (0, 100), (1, 100), (1.5, 100), (2.75, 70), (4, 40), (7, 25), (10, 10), (11, 10), (1e9, 10)],
)
def test_interp(x, y):
    assert interp(x, PTS) == pytest.approx(y)


def test_interp_increasing_and_single_point():
    assert interp(0.5, [(0, 0), (1, 30)]) == pytest.approx(15)
    assert interp(3, [(1, 7)]) == 7
    with pytest.raises(ValueError):
        interp(1, [])


# ------------------------------------------------------------------- classify
@pytest.mark.parametrize(
    "dvi,cls",
    [(100, "healthy"), (80, "healthy"), (79, "stable"), (60, "stable"), (59, "at_risk"), (40, "at_risk"), (39, "critical"), (20, "critical"), (19, "dormant"), (0, "dormant")],
)
def test_classify_boundaries(dvi, cls):
    assert classify(dvi) == cls


# ------------------------------------------------------------------ is_mature
def test_is_mature_basic():
    assert is_mature(sig(**mature_kw()))


@pytest.mark.parametrize(
    "mod",
    [
        dict(deprecated=True),
        dict(repo_status="archived"),
        dict(repo_status="disabled"),
        dict(vulnerabilities=[Vulnerability(id="X", severity="critical")]),
        dict(vulnerabilities=[Vulnerability(id="X", severity="high")]),
        dict(release_dates=regular(9, 30, 3000)),
        dict(release_dates=[]),
        dict(first_release=days_ago(1094)),
        dict(first_release=days_ago(100)),
    ],
)
def test_is_not_mature(mod):
    kw = mature_kw()
    kw.update(mod)
    assert not is_mature(sig(**kw))


@pytest.mark.parametrize(
    "mod",
    [
        dict(first_release=days_ago(1095)),
        dict(release_dates=regular(10, 30, 3000)),
        dict(repo_status="not_found"),
        dict(repo_status="active"),
        dict(vulnerabilities=[Vulnerability(id="X", severity="moderate"), Vulnerability(id="Y", severity="low")]),
    ],
)
def test_is_mature_boundaries(mod):
    kw = mature_kw()
    kw.update(mod)
    assert is_mature(sig(**kw))


def test_is_mature_first_release_falls_back_to_oldest_release_date():
    assert is_mature(sig(release_dates=regular(12, 400, 100), first_release=None))
    assert not is_mature(sig(release_dates=regular(12, 30, 100), first_release=None))


# ------------------------------------------------------------- weights checks
@pytest.mark.parametrize(
    "w",
    [{"nope": 1.0}, {"security": -0.1}, {"security": 1, "release_freshness": -1}, {}, {"security": 0}, {k: 0 for k in KEYS}, {"security": "a"}, {"security": float("nan")}, {"security": float("inf")}],
)
def test_invalid_weights(w):
    with pytest.raises(ValueError):
        score(sig(), w)


def test_weights_normalised_and_missing_default_zero():
    res = score(sig(vulns_checked=True, release_dates=regular(1, 1, 10)), {"security": 3, "release_freshness": 1})
    assert comp(res, "security").weight == pytest.approx(0.75)
    assert comp(res, "release_freshness").weight == pytest.approx(0.25)
    for k in KEYS:
        if k not in ("security", "release_freshness"):
            assert comp(res, k).weight == 0
    assert sum(c.weight for c in res.components) == pytest.approx(1.0)


def test_default_weights_stored_normalised():
    res = score(sig())
    assert [c.key for c in res.components] == KEYS
    assert sum(c.weight for c in res.components) == pytest.approx(1.0)
    assert comp(res, "release_freshness").weight == pytest.approx(0.20)


def test_single_weight_dvi_equals_component():
    res = score(sig(vulns_checked=True, vulnerabilities=[Vulnerability(id="a", severity="critical", fixed_in="1")]), {"security": 1})
    assert res.dvi == 50
    assert res.confidence == 100
    assert res.classification == "at_risk"


def test_custom_weights_zero_on_available_components_gives_zero():
    res = score(sig(vulns_checked=True), {"release_freshness": 1})
    assert res.dvi == 0 and res.confidence == 0 and res.classification == "insufficient_data"


# ------------------------------------------------------- 1. release freshness
def test_release_missing():
    c = comp(score(sig()), "release_freshness")
    assert c.score is None and c.explanation and c.explanation[0].isupper()
    assert "release" in c.explanation.lower()


@pytest.mark.parametrize(
    "d,expected",
    [(0, 100), (100, 100), (180, 100), (272.5, 87.5), (365, 75), (547.5, 62.5), (730, 50), (1095, 37.5), (1460, 25), (2190, 17.5), (2920, 10), (5000, 10)],
)
def test_release_freshness_fewer_than_three_releases(d, expected):
    for n in (1, 2):
        assert s_of("release_freshness", release_dates=regular(n, 500, d)) == pytest.approx(expected)


@pytest.mark.parametrize(
    "gap,expected",
    [(0, 100), (15, 100), (45, 100), (75, 76), (120, 40), (210, 25), (300, 10), (900, 10)],
)
def test_release_freshness_ratio_to_baseline_monthly(gap, expected):
    # 6 releases 30 days apart -> baseline 30
    assert s_of("release_freshness", release_dates=regular(6, 30, gap)) == pytest.approx(expected)


def test_release_baseline_clamped_low():
    # 5-day cadence clamps to 30: gap 120 -> ratio 4 -> 40
    assert s_of("release_freshness", release_dates=regular(6, 5, 120)) == pytest.approx(40)


def test_release_baseline_clamped_high():
    # 700-day cadence clamps to 365: gap 1460 -> ratio 4 -> 40 (unclamped would be ~70)
    assert s_of("release_freshness", release_dates=regular(3, 700, 1460)) == pytest.approx(40)


def test_release_baseline_is_time_weighted_median_of_intervals():
    # 10+50+60+100 = 220 days; half of them (110) is reached inside the 60-day gap -> gap 240 => ratio 4 => 40
    rd = releases([10, 100, 50, 60], 240)
    c = comp(score(sig(release_dates=rd)), "release_freshness")
    assert c.score == pytest.approx(40)
    assert any("60-day" in e for e in c.evidence)


def test_release_bursts_do_not_shorten_the_usual_interval():
    # A minor release about every 200 days, each followed by three quick patches (flask, requests).
    rd = releases([2, 3, 5, 200] * 5, 210)
    c = comp(score(sig(release_dates=rd)), "release_freshness")
    assert c.score == 100  # a plain median would say "a release every 4 days" and score 10
    assert any("200-day" in e for e in c.evidence)


def test_release_order_independent():
    rd = regular(8, 40, 100)
    shuffled = rd[:]
    random.Random(3).shuffle(shuffled)
    assert score(sig(release_dates=rd)) == score(sig(release_dates=shuffled))


def test_release_evidence_example_from_spec():
    c = comp(score(sig(release_dates=regular(5, 196, 412))), "release_freshness")
    ev = " ".join(c.evidence)
    assert "Last release 412 days ago" in ev and "2.1×" in ev and "196-day" in ev


def test_release_evidence_fewer_than_three():
    c = comp(score(sig(release_dates=regular(1, 1, 400))), "release_freshness")
    assert any("400 days" in e for e in c.evidence)


def test_release_mature_floor_50():
    kw = mature_kw()
    assert s_of("release_freshness", **kw) == 50
    assert comp(score(sig(**kw)), "release_freshness").evidence


@pytest.mark.parametrize(
    "mod",
    [dict(deprecated=True), dict(repo_status="archived"), dict(vulnerabilities=[Vulnerability(id="x", severity="high")]), dict(release_dates=regular(9, 30, 3000))],
)
def test_release_no_floor_when_not_mature(mod):
    kw = mature_kw()
    kw.update(mod)
    assert s_of("release_freshness", **kw) == pytest.approx(10)


def test_release_floor_does_not_lower_high_score():
    assert s_of("release_freshness", **mature_kw(release_dates=regular(12, 30, 10))) == 100


def test_release_zero_gap_and_future_release_clamped():
    assert s_of("release_freshness", release_dates=regular(5, 30, -5)) == 100


# ---------------------------------------------------------- 2. commit activity
@pytest.mark.parametrize("c,expected", [(0, 0), (1, 30), (12, 70), (52, 100), (200, 100), (6.5, 30 + 5.5 / 11 * 40)])
def test_commit_count_interp(c, expected):
    assert s_of("commit_activity", commits_last_365d=c) == pytest.approx(expected)


@pytest.mark.parametrize("d,expected", [(0, 100), (90, 100), (227.5, 80), (365, 60), (547.5, 42.5), (730, 25), (1460, 0), (3000, 0)])
def test_last_commit_interp(d, expected):
    assert s_of("commit_activity", last_commit=days_ago(d)) == pytest.approx(expected)


def test_commit_activity_mean_of_subscores():
    assert s_of("commit_activity", commits_last_365d=12, last_commit=days_ago(365)) == pytest.approx(65)


def test_commit_activity_missing_vs_zero():
    assert s_of("commit_activity") is None
    assert s_of("commit_activity", commits_last_365d=0) == 0


def test_commit_activity_evidence_numbers():
    c = comp(score(sig(commits_last_365d=12, last_commit=days_ago(365))), "commit_activity")
    ev = " ".join(c.evidence)
    assert "12 commits" in ev and "365 days" in ev


def test_commit_activity_mature_floor_40():
    assert s_of("commit_activity", **mature_kw(commits_last_365d=0)) == 40
    assert s_of("commit_activity", **mature_kw(commits_last_365d=52)) == 100
    assert s_of("commit_activity", **mature_kw()) is None


# ----------------------------------------------------- 3. contributor diversity
@pytest.mark.parametrize(
    "authors,expected",
    [
        ({"a": 10}, 30),
        ({"a": 5, "b": 5}, 55),
        ({"a": 91, "b": 9}, 40),
        ({"a": 90, "b": 10}, 55),
        ({"a": 4, "b": 3, "c": 3}, 70),
        ({"a": 1, "b": 1, "c": 1, "d": 1}, 80),
        ({k: 1 for k in "abcde"}, 90),
        ({k: 1 for k in "abcdefgh"}, 100),
        ({k: 1 for k in "abcdefghijkl"}, 100),
        ({"a": 93, **{k: 1 for k in "bcdefgh"}}, 85),
        ({"a": 1, "b": 0}, 55 - 15),
    ],
)
def test_contributor_from_authors(authors, expected):
    assert s_of("contributor_diversity", commit_authors_recent=authors) == pytest.approx(expected)


@pytest.mark.parametrize("cc,expected", [(0, 0), (1, 25), (3, 50), (10, 80), (30, 100), (100, 100), (2, 37.5)])
def test_contributor_from_count(cc, expected):
    assert s_of("contributor_diversity", contributors_count=cc) == pytest.approx(expected)


def test_contributor_authors_win_over_count():
    assert s_of("contributor_diversity", commit_authors_recent={"a": 1}, contributors_count=100) == 30


def test_contributor_empty_authors():
    assert s_of("contributor_diversity", commit_authors_recent={}) == 0
    # Nobody committed for a year. How many people ever took part does not make the work "shared".
    assert s_of("contributor_diversity", commit_authors_recent={}, contributors_count=300) == 0
    assert s_of("contributor_diversity", contributors_count=10) == 80  # recent authors not available at all
    assert s_of("contributor_diversity") is None
    assert s_of("contributor_diversity", commit_authors_prior={"a": 1}) is None


def test_contributor_mature_floor_30():
    assert s_of("contributor_diversity", **mature_kw(commit_authors_recent={})) == 30
    assert s_of("contributor_diversity", **mature_kw(commit_authors_recent={"a": 5, "b": 5})) == 55
    assert s_of("contributor_diversity", **mature_kw()) is None


def test_contributor_evidence_mentions_counts():
    c = comp(score(sig(commit_authors_recent={"a": 91, "b": 9})), "contributor_diversity")
    ev = " ".join(c.evidence)
    assert "2 " in ev and "91" in ev


# -------------------------------------------------------------- 4. responsiveness
@pytest.mark.parametrize("d,expected", [(0, 100), (0.0, 100), (2, 100), (8, 85), (14, 70), (60, 35), (120, 17.5), (180, 0), (400, 0)])
def test_response_median(d, expected):
    assert s_of("responsiveness", median_issue_response_days=d) == pytest.approx(expected)


@pytest.mark.parametrize("closed,open_,expected", [(50, 50, 60), (80, 20, 100), (0, 10, 0), (100, 0, 100), (25, 75, 30), (90, 10, 100)])
def test_issue_closure_ratio(closed, open_, expected):
    assert s_of("responsiveness", closed_issues_last_365d=closed, open_issues=open_) == pytest.approx(expected)


@pytest.mark.parametrize("merged,open_,expected", [(50, 50, 60), (80, 20, 100), (0, 10, 0), (40, 10, 100), (30, 10, 100 - 40 * 0.05 / 0.3)])
def test_pr_merge_ratio(merged, open_, expected):
    assert s_of("responsiveness", merged_prs_last_365d=merged, open_prs=open_) == pytest.approx(expected)


def test_responsiveness_missing_pieces():
    assert s_of("responsiveness") is None
    assert s_of("responsiveness", closed_issues_last_365d=0, open_issues=0) is None
    assert s_of("responsiveness", closed_issues_last_365d=5) is None
    assert s_of("responsiveness", open_issues=5) is None
    assert s_of("responsiveness", merged_prs_last_365d=0, open_prs=0) is None
    assert s_of("responsiveness", open_prs=3) is None


def test_responsiveness_mean():
    assert s_of("responsiveness", median_issue_response_days=14, closed_issues_last_365d=50, open_issues=50) == pytest.approx(65)
    assert s_of("responsiveness", median_issue_response_days=2, closed_issues_last_365d=50, open_issues=50, merged_prs_last_365d=0, open_prs=10) == pytest.approx(53.33333, rel=1e-4)
    # five pull requests say half as much as ten
    assert s_of("responsiveness", median_issue_response_days=2, closed_issues_last_365d=50, open_issues=50, merged_prs_last_365d=0, open_prs=5) == pytest.approx(64)


def test_responsiveness_needs_something_to_judge():
    few = dict(closed_issues_last_365d=0, open_issues=3, merged_prs_last_365d=0, open_prs=4)
    c = comp(score(sig(**few)), "responsiveness")
    assert c.score is None and "too few" in c.explanation and len(c.evidence) == 2
    assert s_of("responsiveness", **{**few, "open_prs": 7}) == 0  # ten in total, none of them handled
    # one issue answered late is not a habit
    assert s_of("responsiveness", **few, median_issue_response_days=400) is None


def test_responsiveness_evidence():
    c = comp(score(sig(median_issue_response_days=14, closed_issues_last_365d=50, open_issues=50)), "responsiveness")
    ev = " ".join(c.evidence)
    assert "14" in ev and "50" in ev


# ------------------------------------------------------- 5. maintainer activity
@pytest.mark.parametrize(
    "prior,recent,expected",
    [
        # weighted by commits: whoever wrote 10 of 15 is still there -> 2/3 retention
        ({"a": 10, "b": 5}, {"a": 3}, 60 + 40 / 3),
        ({"a": 10, "b": 5}, {"b": 3}, 10 + 100 / 3),
        ({"a": 10, "b": 5}, {"a": 3, "c": 2}, 70 + 40 / 3),
        ({"a": 10, "b": 5}, {"a": 3, "b": 1}, 100),
        ({"a": 10, "b": 5}, {"a": 3, "b": 1, "c": 1}, 100),
        ({"a": 1, "b": 1, "c": 1, "d": 1}, {"a": 1}, 35),
        ({"a": 1, "b": 1, "c": 1, "d": 1}, {"a": 1, "z": 1}, 45),
        ({"a": 5}, {}, 10),
        ({"a": 5}, {"z": 1}, 20),
        ({"a": 5}, None, 10),
        ({"a": 5}, {"a": 1}, 100),
        ({"a": 1, "b": 1, "c": 1, "d": 1}, {"z": 1}, 20),
        # prior empty/None -> recent author count, once they did more than a stray fix
        (None, {"a": 12}, 60),
        ({}, {"a": 12}, 60),
        (None, {"a": 6, "b": 6}, 80),
        (None, {"a": 10, "b": 1, "c": 1}, 100),
        ({}, {k: 2 for k in "abcdef"}, 100),
        (None, {"a": 1}, 18),
        ({}, {"a": 1, "b": 1}, 80 * (0.3 + 0.7 / 11)),
        # nothing active
        ({}, {}, 5),
        ({}, None, 5),
        (None, {}, 5),
    ],
)
def test_maintainer_activity(prior, recent, expected):
    assert s_of("maintainer_activity", commit_authors_prior=prior, commit_authors_recent=recent) == pytest.approx(expected)


def test_maintainer_missing_when_both_none():
    assert s_of("maintainer_activity") is None


def test_maintainer_bonus_capped_at_100():
    assert s_of("maintainer_activity", commit_authors_prior={"a": 1, "b": 1}, commit_authors_recent={"a": 1, "z": 1}) == pytest.approx(70)


def test_maintainer_mature_floor_30():
    assert s_of("maintainer_activity", **mature_kw(commit_authors_prior={}, commit_authors_recent={})) == 30
    assert s_of("maintainer_activity", **mature_kw(commit_authors_prior={"a": 1}, commit_authors_recent={})) == 30
    assert s_of("maintainer_activity", **mature_kw()) is None


def test_maintainer_evidence_counts():
    c = comp(score(sig(commit_authors_prior={"a": 10, "b": 5}, commit_authors_recent={"a": 3})), "maintainer_activity")
    ev = " ".join(c.evidence)
    assert "1 of 2" in ev


# ------------------------------------------------------------------ 6. security
def vuln(sev, fixed="9.9.9", i="V"):
    return Vulnerability(id=i, severity=sev, fixed_in=fixed)


def test_security_unchecked_is_missing_even_with_vulns():
    assert s_of("security") is None
    assert s_of("security", vulnerabilities=[vuln("critical")]) is None


def test_security_clean():
    c = comp(score(sig(vulns_checked=True)), "security")
    assert c.score == 100 and "No known vulnerabilities" in " ".join([c.explanation] + c.evidence)


@pytest.mark.parametrize(
    "sev,expected",
    [("critical", 50), ("high", 65), ("moderate", 80), ("low", 90), ("unknown", 80), ("weird", 80)],
)
def test_security_penalties(sev, expected):
    assert s_of("security", vulns_checked=True, vulnerabilities=[vuln(sev)]) == expected


@pytest.mark.parametrize("sev,expected", [("critical", 40), ("high", 55), ("moderate", 70), ("low", 80), ("unknown", 70)])
def test_security_no_fix_extra_penalty(sev, expected):
    assert s_of("security", vulns_checked=True, vulnerabilities=[vuln(sev, fixed=None)]) == expected


def test_security_accumulates_and_floors_at_zero():
    assert s_of("security", vulns_checked=True, vulnerabilities=[vuln("critical", i="1"), vuln("high", i="2")]) == 15
    assert s_of("security", vulns_checked=True, vulnerabilities=[vuln("critical", i=str(i)) for i in range(3)]) == 0
    assert s_of("security", vulns_checked=True, vulnerabilities=[vuln("low", i=str(i)) for i in range(3)]) == 70
    assert s_of("security", vulns_checked=True, vulnerabilities=[vuln("critical", None, str(i)) for i in range(5)]) == 0


def test_security_evidence_lists_ids_and_counts():
    c = comp(score(sig(vulns_checked=True, vulnerabilities=[vuln("critical", None, "GHSA-aaaa"), vuln("low", "1.2.3", "GHSA-bbbb")])), "security")
    ev = " ".join(c.evidence)
    assert "GHSA-aaaa" in ev and "GHSA-bbbb" in ev and "critical" in ev and "no fix" in ev.lower() and "1.2.3" in ev


# ------------------------------------------------------------ 7. repository status
@pytest.mark.parametrize("st,expected", [("active", 100), ("archived", 0), ("disabled", 0), ("not_found", 20), (None, None), ("weird", None)])
def test_repository_status(st, expected):
    assert s_of("repository_status", repo_status=st) == expected


# ------------------------------------------------------------------ aggregation
def test_all_missing():
    res = score(sig())
    assert res.dvi == 0 and res.confidence == 0 and res.confidence_label == "low"
    assert res.classification == "insufficient_data"
    assert all(c.score is None for c in res.components)
    assert all(c.explanation for c in res.components)
    assert res.caps == []
    assert res.model_version == MODEL_VERSION == "dvi-1.1"


def test_healthy_package():
    res = score(healthy())
    assert res.dvi == 100 and res.classification == "healthy"
    assert res.confidence == 100 and res.confidence_label == "high"
    assert res.deterioration.level == "none"
    assert all(c.score == 100 for c in res.components), [(c.key, c.score) for c in res.components]


def test_registry_and_vulnerability_data_alone_are_insufficient():
    # release (0.20, 100) + security (0.15, 50) => available exactly 0.35, but nothing says anyone maintains it
    res = score(sig(release_dates=regular(1, 1, 10), vulns_checked=True, vulnerabilities=[vuln("critical")]))
    assert comp(res, "release_freshness").score == 100 and comp(res, "security").score == 50
    assert res.dvi == 59  # (0.2*100 + 0.15*50) / 0.35 = 78.57, limited by the critical vulnerability
    assert res.confidence == 35 and res.confidence_label == "low"
    assert res.classification == "insufficient_data"


def test_just_under_035_is_insufficient():
    # release .20 + repository_status .05 + ... = .25 ; commit .15 => .40, so use contributor? choose security .15 + repo .05 = .20
    res = score(sig(vulns_checked=True, repo_status="active"))
    assert res.confidence == 20
    assert res.classification == "insufficient_data"
    assert res.dvi == 100  # still reported


def test_035_via_three_components_float_tolerance():
    # contributor (via contributors_count) .15 + responsiveness .15 + repo .05 = .35 (float-sensitive)
    res = score(sig(contributors_count=10, median_issue_response_days=1, repo_status="active"))
    assert res.confidence == 35
    assert res.classification == "healthy"


def test_insufficient_overridden_by_deprecation_and_archive():
    res = score(sig(deprecated=True, vulns_checked=True))
    assert res.classification != "insufficient_data"
    res = score(sig(repo_status="archived"))
    assert res.classification != "insufficient_data"
    res = score(sig(repo_status="disabled"))
    assert res.classification != "insufficient_data"
    res = score(sig(repo_status="not_found"))
    assert res.classification == "insufficient_data"


@pytest.mark.parametrize(
    "conf,label",
    [(100, "high")],
)
def test_confidence_label_high(conf, label):
    assert score(healthy()).confidence_label == label


def test_confidence_labels_boundaries():
    # 0.20 + 0.15 + 0.15 + 0.15 = .65 -> medium ; + .05 +.15 ... -> .75 high
    base = dict(release_dates=regular(1, 1, 10), commits_last_365d=60, contributors_count=10)
    res = score(sig(**base))  # .20+.15+.15 = .50
    assert res.confidence == 50 and res.confidence_label == "medium"
    res = score(sig(**base, repo_status="active", median_issue_response_days=1))  # .70
    assert res.confidence == 70 and res.confidence_label == "medium"
    res = score(sig(**base, repo_status="active", median_issue_response_days=1, vulns_checked=True))  # .85
    assert res.confidence == 85 and res.confidence_label == "high"
    res = score(sig(release_dates=regular(1, 1, 10)))  # .20
    assert res.confidence == 20 and res.confidence_label == "low"
    res = score(sig(release_dates=regular(1, 1, 10), commits_last_365d=5, vulns_checked=True, repo_status="active"))  # .55
    assert res.confidence == 55 and res.confidence_label == "medium"


def test_confidence_exact_boundaries_with_custom_weights():
    # weights chosen so available is exactly 0.75 / 0.45
    w = {"release_freshness": 0.75, "commit_activity": 0.25}
    res = score(sig(release_dates=regular(1, 1, 10)), w)
    assert res.confidence == 75 and res.confidence_label == "high"
    w = {"release_freshness": 0.45, "commit_activity": 0.55}
    res = score(sig(release_dates=regular(1, 1, 10)), w)
    assert res.confidence == 45 and res.confidence_label == "medium"
    w = {"release_freshness": 0.44, "commit_activity": 0.56}
    res = score(sig(release_dates=regular(1, 1, 10)), w)
    assert res.confidence == 44 and res.confidence_label == "low"


def test_rounding_half_up():
    # release 100 (w 0.5) + security 85?? build a 50/50 mix producing x.5
    # contributor diversity 25 (one contributor) and release 100 -> mean 62.5 -> 63 under half-up (banker's would give 62)
    res = score(sig(release_dates=regular(1, 1, 10), contributors_count=1), {"release_freshness": 1, "contributor_diversity": 1})
    assert res.dvi == 63


def test_dvi_clamped_0_100():
    res = score(healthy())
    assert 0 <= res.dvi <= 100


# -------------------------------------------------------------------------- caps
def test_deprecated_cap():
    h = healthy()
    h.deprecated = True
    h.deprecation_message = "use other-lib"
    res = score(h)
    assert res.dvi == 15 and res.classification == "dormant"
    assert len(res.caps) == 1 and "deprecated" in res.caps[0].lower() and "15" in res.caps[0]


@pytest.mark.parametrize("st", ["archived", "disabled"])
def test_archived_cap(st):
    h = healthy()
    h.repo_status = st
    res = score(h)
    assert res.dvi == 25 and res.classification == "critical"
    assert len(res.caps) == 1
    assert st in res.caps[0].lower() and "25" in res.caps[0]


def test_both_caps_applied_in_order_lowest_wins():
    h = healthy()
    h.deprecated = True
    h.repo_status = "archived"
    res = score(h)
    assert res.dvi == 15
    assert len(res.caps) == 2
    assert "deprecated" in res.caps[0].lower() and ("archived" in res.caps[1].lower())


def test_cap_does_not_raise_low_score():
    res = score(sig(deprecated=True, vulns_checked=True, vulnerabilities=[vuln("critical", None, str(i)) for i in range(3)]))
    assert res.dvi == 0 and res.classification == "dormant"


def test_no_caps_for_not_found_or_healthy():
    h = healthy()
    h.repo_status = "not_found"
    assert score(h).caps == []
    assert score(healthy()).caps == []


# --------------------------------------------------------------- text and purity
def test_every_component_has_explanation_and_evidence_when_data_present():
    res = score(healthy())
    for c in res.components:
        assert c.explanation.strip() and c.explanation.rstrip().endswith(".")
        assert c.evidence and all(e.strip() for e in c.evidence)
        if c.key != "repository_status":
            assert any(ch.isdigit() for e in c.evidence for ch in e), c.key


def test_missing_component_explanations_say_what_is_missing():
    res = score(sig())
    for c in res.components:
        assert c.explanation.strip()
        low = c.explanation.lower()
        assert any(w in low for w in ("no ", "not ", "could not", "unavailable", "missing", "unknown")), c.key


def test_no_abandonment_probability_language():
    for s in (healthy(), sig(), sig(deprecated=True, repo_status="archived", release_dates=regular(8, 30, 900))):
        res = score(s)
        text = " ".join([c.explanation + " " + " ".join(c.evidence) for c in res.components] + res.caps).lower()
        assert "probab" not in text and "likelihood" not in text


def test_deterministic_and_pure():
    s = healthy()
    before = copy.deepcopy(s)
    a, b = score(s), score(s)
    assert a == b
    assert dataclasses.asdict(a) == dataclasses.asdict(b)
    assert s == before


def test_deterioration_included():
    res = score(sig(release_dates=regular(8, 30, 500), commits_last_365d=0, commits_prev_365d=100, last_commit=days_ago(500)))
    assert res.deterioration.level in ("moderate", "high")
    assert res.deterioration.findings


def test_future_now_independent_of_wall_clock():
    s1 = sig(release_dates=regular(6, 30, 75))
    s2 = dataclasses.replace(s1, now=s1.now + timedelta(days=0))
    assert score(s1) == score(s2)


def test_mature_package_old_but_stable_is_not_dormant():
    # The classic "finished" library: 12 releases, old, quiet. Floors should keep it out of dormant.
    s = sig(
        first_release=days_ago(3500),
        release_dates=regular(12, 60, 1500),
        commits_last_365d=0,
        last_commit=days_ago(1400),
        commit_authors_recent={},
        commit_authors_prior={},
        vulns_checked=True,
        repo_status="active",
    )
    res = score(s)
    assert res.dvi >= 40, res.dvi
    assert res.classification in ("at_risk", "stable")
    # same facts but deprecated drops hard
    s.deprecated = True
    assert score(s).dvi == 15


def test_abandoned_package_is_low():
    s = sig(
        first_release=days_ago(2000),
        release_dates=regular(5, 60, 1500),
        commits_last_365d=0,
        last_commit=days_ago(1500),
        commit_authors_recent={},
        commit_authors_prior={"a": 10},
        contributors_count=2,
        open_issues=60,
        open_prs=12,
        vulns_checked=True,
        repo_status="active",
    )
    res = score(s)
    assert res.dvi < 40


# ---- project-level overall DVI (shared by API, pipeline and CLI)
from app.services.scoring.project import overall_dvi as _overall


def test_overall_dvi_empty_and_unscored():
    assert _overall([]) is None
    assert _overall([(None, None, None, False)]) is None


def test_overall_dvi_confidence_weighted():
    assert _overall([(10, "dormant", 90, False), (80, "insufficient_data", 20, False)]) == 23


def test_overall_dvi_explicit_end_half_weight():
    assert _overall([(10, "dormant", 20, True), (90, "healthy", 100, False)]) == 63


def test_overall_dvi_explicit_end_keeps_higher_confidence():
    assert _overall([(10, "dormant", 90, True), (90, "healthy", 90, False)]) == 50


def test_overall_dvi_zero_confidence_floor():
    assert _overall([(50, "insufficient_data", 0, False)]) == 50
