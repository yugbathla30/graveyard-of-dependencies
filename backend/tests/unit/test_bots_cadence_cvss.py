from __future__ import annotations

import pytest

from app.services.bots import is_bot
from app.services.cadence import release_gaps, typical_gap
from app.services.cvss import base_score, severity_from_vector

from ._helpers import regular, releases


@pytest.mark.parametrize("name", ["dependabot[bot]", "github-actions[bot]", "renovate", "Renovate Bot", "pyup-bot",
                                  "semantic-release-bot", "k8s-ci-robot", "GitHub Actions", "bot", "allcontributors[bot]"])
def test_bots_are_recognised(name):
    assert is_bot(name)


@pytest.mark.parametrize("name", ["alex", "talbot", "abbot", "robotnik", "botond", "unknown", "", None, "Robert Abbot"])
def test_people_are_not_bots(name):
    assert not is_bot(name)


def test_release_gaps_sorts_and_handles_short_input():
    assert release_gaps([]) == [] and release_gaps(regular(1, 1, 5)) == []
    rd = releases([10, 40], 5)
    assert release_gaps(rd[::-1]) == [10, 40]


@pytest.mark.parametrize("gaps,expected", [
    ([], None), ([0, 0], None), ([30], 30), ([30] * 9, 30),
    ([1, 1, 1, 1, 200], 200),            # a burst does not outweigh the long wait
    ([10, 100, 50, 60], 60),
    ([100, 100, 100, 150], 100),         # one longer gap does not take over
])
def test_typical_gap(gaps, expected):
    assert typical_gap(gaps) == expected


# Scores published by FIRST / NVD for these vectors.
@pytest.mark.parametrize("vector,score,label", [
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8, "critical"),
    ("CVSS:3.0/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H", 10.0, "critical"),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N", 7.5, "high"),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N", 6.1, "moderate"),
    ("CVSS:3.1/AV:L/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H", 7.8, "high"),
    ("CVSS:3.1/AV:N/AC:H/PR:N/UI:R/S:U/C:L/I:N/A:N", 3.1, "low"),
])
def test_cvss_v3(vector, score, label):
    assert base_score(vector) == score and severity_from_vector(vector) == label


@pytest.mark.parametrize("vector", ["", "AV:N/AC:L/Au:N/C:P/I:P/A:P", "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N", "CVSS:3.1/AV:N",
                                    "CVSS:3.1/AV:Z/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", None,
                                    "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N"])
def test_cvss_unreadable_or_zero(vector):
    assert severity_from_vector(vector) is None
