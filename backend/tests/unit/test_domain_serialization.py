from __future__ import annotations

import json
from datetime import datetime, timezone

from app.domain import (
    MODEL_VERSION,
    HealthResult,
    SourceRef,
    Vulnerability,
    health_to_dict,
    signals_from_dict,
    signals_to_dict,
)
from app.services.scoring.dvi import score

from ._helpers import NOW, days_ago, regular, sig


def rich():
    return sig(
        latest_version="1.2.3",
        release_dates=regular(5, 30, 10),
        first_release=days_ago(900),
        deprecated=True,
        deprecation_message="moved",
        description="desc é",
        keywords=["a", "b"],
        license="MIT",
        repo_url="https://github.com/o/r",
        repo_status="active",
        stars=5,
        last_commit=datetime(2026, 5, 1, 12, 34, 56, 789012, tzinfo=timezone.utc),
        commits_last_365d=0,
        commits_prev_365d=3,
        commit_authors_recent={},
        commit_authors_prior={"a": 1},
        contributors_count=2,
        open_issues=0,
        open_prs=1,
        closed_issues_last_365d=4,
        merged_prs_last_365d=5,
        median_issue_response_days=0.0,
        vulnerabilities=[Vulnerability(id="GHSA-1", summary="s", severity="high", aliases=["CVE-1"], fixed_in="1.0.1", url="https://x")],
        vulns_checked=True,
        sources={"registry": SourceRef("npm", "https://registry.npmjs.org/pkg", NOW)},
    )


def test_roundtrip_rich():
    s = rich()
    d = signals_to_dict(s)
    d2 = json.loads(json.dumps(d))
    assert signals_from_dict(d2) == s


def test_roundtrip_minimal_preserves_none_and_empty():
    s = sig()
    back = signals_from_dict(json.loads(json.dumps(signals_to_dict(s))))
    assert back == s
    assert back.commits_last_365d is None and back.commit_authors_recent is None
    assert back.vulns_checked is False


def test_zero_and_empty_dict_not_conflated_with_none():
    s = sig(commits_last_365d=0, commit_authors_recent={}, median_issue_response_days=0.0)
    back = signals_from_dict(json.loads(json.dumps(signals_to_dict(s))))
    assert back.commits_last_365d == 0 and back.commit_authors_recent == {} and back.median_issue_response_days == 0.0


def test_datetimes_serialised_utc_iso():
    d = signals_to_dict(rich())
    assert d["now"].endswith("+00:00") and isinstance(d["release_dates"][0], str)
    assert signals_from_dict(d).now.tzinfo is not None


def test_naive_datetime_strings_become_utc():
    d = signals_to_dict(sig())
    d["now"] = "2026-06-01T00:00:00"
    assert signals_from_dict(d).now == NOW


def test_z_suffix_accepted():
    d = signals_to_dict(sig())
    d["now"] = "2026-06-01T00:00:00Z"
    assert signals_from_dict(d).now == NOW


def test_scoring_is_stable_across_roundtrip():
    s = rich()
    back = signals_from_dict(json.loads(json.dumps(signals_to_dict(s))))
    assert score(s) == score(back)


def test_health_to_dict_is_json_serialisable_and_complete():
    res = score(rich())
    d = health_to_dict(res)
    text = json.dumps(d)
    back = json.loads(text)
    assert set(back) == {"dvi", "classification", "confidence", "confidence_label", "components", "caps", "deterioration", "model_version"}
    assert back["model_version"] == MODEL_VERSION
    assert back["components"][0].keys() == {"key", "weight", "score", "explanation", "evidence"}
    assert back["deterioration"].keys() == {"level", "findings", "abandonment_evidence"}
    assert isinstance(res, HealthResult)


def test_health_none_scores_serialise_as_null():
    d = json.loads(json.dumps(health_to_dict(score(sig()))))
    assert all(c["score"] is None for c in d["components"])
