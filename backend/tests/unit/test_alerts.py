from __future__ import annotations

import pytest

from app.domain import SnapshotSummary
from app.services.monitoring.alerts import diff_snapshots


def S(cls="healthy", dvi=90, dep=False, arch=False, vulns=(), det="none"):
    return SnapshotSummary(classification=cls, dvi=dvi, deprecated=dep, archived=arch, vuln_ids=list(vulns), deterioration_level=det)


K = "npm:x"


def kinds(alerts):
    return [a.kind for a in alerts]


def test_no_change_no_alerts():
    assert diff_snapshots({K: S()}, {K: S()}) == []


def test_empty_inputs():
    assert diff_snapshots({}, {}) == []
    assert diff_snapshots({K: S()}, {}) == []
    assert diff_snapshots({}, {K: S()}) == []


def test_only_packages_in_both():
    prev = {"npm:a": S("healthy"), "npm:gone": S("healthy")}
    curr = {"npm:a": S("critical", 30), "npm:new": S("dormant", 5)}
    out = diff_snapshots(prev, curr)
    assert [a.package for a in out] == ["npm:a"]


def test_classification_drop_message_exact():
    out = diff_snapshots({K: S("stable", 72)}, {K: S("at_risk", 51)})
    assert len(out) == 1
    a = out[0]
    assert a.kind == "classification_drop" and a.package == K
    assert a.message == "`x` moved from Stable to At Risk (DVI 72 → 51)"


@pytest.mark.parametrize(
    "p,c,label",
    [
        ("healthy", "stable", "Healthy to Stable"),
        ("stable", "at_risk", "Stable to At Risk"),
        ("at_risk", "critical", "At Risk to Critical"),
        ("critical", "dormant", "Critical to Dormant"),
        ("healthy", "dormant", "Healthy to Dormant"),
    ],
)
def test_all_drop_labels(p, c, label):
    out = diff_snapshots({K: S(p, 80)}, {K: S(c, 10)})
    assert label in out[0].message


@pytest.mark.parametrize(
    "p,c",
    [
        ("stable", "healthy"),
        ("critical", "at_risk"),
        ("dormant", "healthy"),
        ("stable", "stable"),
        ("healthy", "insufficient_data"),
        ("insufficient_data", "dormant"),
        ("insufficient_data", "insufficient_data"),
        ("dormant", "insufficient_data"),
        ("healthy", "weird"),
    ],
)
def test_no_drop(p, c):
    assert diff_snapshots({K: S(p, 50)}, {K: S(c, 50)}) == []


def test_drop_with_same_dvi_still_fires_on_classification():
    assert kinds(diff_snapshots({K: S("stable", 60)}, {K: S("at_risk", 60)})) == ["classification_drop"]


def test_dvi_decline_within_class_no_alert():
    assert diff_snapshots({K: S("stable", 79)}, {K: S("stable", 60)}) == []


def test_deprecated_flag():
    out = diff_snapshots({K: S()}, {K: S(dep=True)})
    assert kinds(out) == ["deprecated"]
    assert "`x`" in out[0].message and "deprecated" in out[0].message.lower()
    assert diff_snapshots({K: S(dep=True)}, {K: S(dep=True)}) == []
    assert diff_snapshots({K: S(dep=True)}, {K: S(dep=False)}) == []


def test_archived_flag():
    out = diff_snapshots({K: S()}, {K: S(arch=True)})
    assert kinds(out) == ["archived"]
    assert "archived" in out[0].message.lower()
    assert diff_snapshots({K: S(arch=True)}, {K: S(arch=True)}) == []
    assert diff_snapshots({K: S(arch=True)}, {K: S()}) == []


def test_new_vulnerabilities_single_alert_sorted():
    out = diff_snapshots({K: S(vulns=["A-1"])}, {K: S(vulns=["Z-9", "A-1", "B-2"])})
    assert kinds(out) == ["new_vulnerability"]
    msg = out[0].message
    assert msg.index("B-2") < msg.index("Z-9") and "A-1" not in msg
    assert "2 new vulnerabilities" in msg


def test_single_new_vulnerability_wording():
    out = diff_snapshots({K: S()}, {K: S(vulns=["GHSA-1"])})
    assert "1 new vulnerability" in out[0].message and "GHSA-1" in out[0].message


def test_removed_vulns_no_alert_and_dup_ids_collapse():
    assert diff_snapshots({K: S(vulns=["A", "B"])}, {K: S(vulns=["A"])}) == []
    out = diff_snapshots({K: S()}, {K: S(vulns=["A", "A", "A"])})
    assert "1 new vulnerability" in out[0].message


@pytest.mark.parametrize("p,fires", [("none", True), ("low", True), ("moderate", True), ("unknown", True), ("high", False)])
def test_deterioration_to_high(p, fires):
    out = diff_snapshots({K: S(det=p)}, {K: S(det="high")})
    assert (kinds(out) == ["deterioration"]) is fires


@pytest.mark.parametrize("c", ["none", "low", "moderate", "unknown"])
def test_deterioration_not_high_no_alert(c):
    assert diff_snapshots({K: S(det="none")}, {K: S(det=c)}) == []


def test_multiple_alerts_sorted_by_package_then_kind():
    prev = {"pypi:b": S(), "npm:z": S(), "npm:a": S()}
    curr = {
        "pypi:b": S("dormant", 5, dep=True, arch=True, vulns=["V1"], det="high"),
        "npm:z": S(arch=True),
        "npm:a": S("critical", 30, dep=True),
    }
    out = diff_snapshots(prev, curr)
    assert [(a.package, a.kind) for a in out] == [
        ("npm:a", "classification_drop"),
        ("npm:a", "deprecated"),
        ("npm:z", "archived"),
        ("pypi:b", "archived"),
        ("pypi:b", "classification_drop"),
        ("pypi:b", "deprecated"),
        ("pypi:b", "deterioration"),
        ("pypi:b", "new_vulnerability"),
    ]


def test_message_uses_name_without_ecosystem_prefix():
    out = diff_snapshots({"pypi:foo-bar": S()}, {"pypi:foo-bar": S(dep=True)})
    assert out[0].message.startswith("`foo-bar`") and out[0].package == "pypi:foo-bar"


def test_scoped_npm_name_in_message():
    out = diff_snapshots({"npm:@types/node": S()}, {"npm:@types/node": S(dep=True)})
    assert out[0].message.startswith("`@types/node`")


def test_deterministic():
    prev = {K: S("healthy")}
    curr = {K: S("dormant", 1, dep=True)}
    assert diff_snapshots(prev, curr) == diff_snapshots(prev, curr)
