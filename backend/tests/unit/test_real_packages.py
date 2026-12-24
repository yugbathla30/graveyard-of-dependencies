"""Does the score agree with what is generally known about real packages?

``fixtures/real_packages.json`` holds what the registries, git histories and GitHub said about real npm and PyPI
packages on one day (committers are anonymised, and only the newest 60 releases are kept). Each one belongs to a group:

- ``active``: maintained, used and released today (react, django, numpy)
- ``finished``: small and quiet, because nothing has to change any more (once, inherits, es-errors)
- ``abandoned``: still used, but nobody works on it while issues pile up (react-scripts, karma, toml)
- ``replaced``: the project goes on under another name (babel-core, PyPDF2)
- ``declared dead``: deprecated on the registry, or its repository is archived (request, tslint)

A change to the scoring model that moves a package out of its band shows up here by name.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median

import pytest

from app.domain import PackageSignals
from app.services.scoring.dvi import score

DATA = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "real_packages.json").read_text(encoding="utf-8"))
NOW = datetime.fromisoformat(DATA["captured"])
PACKAGES = {f"{p['ecosystem']}:{p['name']}": p for p in DATA["packages"]}
# group -> lowest and highest DVI
BANDS = {"active": (70, 100), "finished": (40, 100), "abandoned": (0, 49), "replaced": (0, 49), "declared dead": (0, 25)}


def signals(p: dict) -> PackageSignals:
    def ago(days):
        return None if days is None else NOW - timedelta(days=days)

    issues, prs = p.get("issues", (None, None)), p.get("prs", (None, None))
    return PackageSignals(
        p["ecosystem"], p["name"], NOW, latest_version=p.get("version"), deprecated=p.get("deprecated", False),
        first_release=ago(p.get("first_release")), release_dates=[ago(d) for d in p["releases"]],
        repo_url=f"https://github.com/{p['repo']}", repo_name=p.get("now_called", p["repo"]), repo_status=p["status"], stars=p["stars"],
        commits_last_365d=p["commits"][0], commits_prev_365d=p["commits"][1],
        commit_authors_recent=p["people"][0], commit_authors_prior=p["people"][1],
        bot_commits_recent=p["bots"][0], bot_commits_prior=p["bots"][1],
        last_commit=ago(p.get("last_commit")), last_human_commit=ago(p.get("last_human_commit")),
        recent_authors_sampled=p.get("sampled", False), open_items=p.get("open"),
        open_issues=issues[0], closed_issues_last_365d=issues[1], open_prs=prs[0], merged_prs_last_365d=prs[1],
        vulns_checked=True)


def dvis(group: str) -> dict:
    return {k: score(signals(p)).dvi for k, p in PACKAGES.items() if p["group"] == group}


@pytest.mark.parametrize("key", PACKAGES)
def test_score_is_in_the_band_of_its_group(key):
    p = PACKAGES[key]
    low, high = BANDS[p["group"]]
    h = score(signals(p))
    assert low <= h.dvi <= high, f"{key} is {p['group']} but scores {h.dvi}: " + str({c.key: c.score for c in h.components})


def test_groups_are_clearly_apart():
    active, finished, abandoned = (sorted(dvis(g).values()) for g in ("active", "finished", "abandoned"))
    assert median(active) >= 95 and median(finished) >= 60 and median(abandoned) <= 35
    assert active[0] > abandoned[-1]
    assert sum(v >= 80 for v in active) / len(active) >= 0.9


def test_a_quiet_library_scores_better_than_an_abandoned_one():
    """``once`` and ``react-scripts`` have the same commit history: none. The open issues tell them apart."""
    finished = [v for k, v in dvis("finished").items() if PACKAGES[k]["commits"][0] == 0]
    abandoned = [v for k, v in dvis("abandoned").items() if PACKAGES[k]["commits"][0] == 0]
    assert len(finished) >= 30 and len(abandoned) >= 10 and median(finished) - median(abandoned) >= 25
