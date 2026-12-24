from types import SimpleNamespace as NS

from app.api.v1.common import summarize


def row(direct, dvi, cls, conf, signals=None):
    return (NS(direct=direct, dvi=None), NS(dvi=dvi, classification=cls, confidence=conf, deterioration_level="none",
                                                 signals=signals or {}))


def test_empty_is_none():
    assert summarize([])["overall_dvi"] is None


def test_insufficient_data_still_counts_with_low_weight():
    rows = [row(True, 10, "dormant", 90), row(True, 80, "insufficient_data", 20)]
    # (0.9*10 + 0.2*80) / 1.1 = 22.7 -> 23
    assert summarize(rows)["overall_dvi"] == 23


def test_transitive_and_unscored_excluded():
    rows = [row(True, 70, "stable", 100), row(False, 0, "dormant", 100), (NS(direct=True, dvi=None), None)]
    s = summarize(rows)
    assert s["overall_dvi"] == 70
    assert s["total"] == 3
    assert s["counts"]["dormant"] == 1


def test_deprecated_low_confidence_gets_half_weight():
    rows = [row(True, 10, "dormant", 20, {"deprecated": True}), row(True, 90, "healthy", 100)]
    # (0.5*10 + 1*90) / 1.5 = 63.3 -> 63
    assert summarize(rows)["overall_dvi"] == 63


def test_zero_confidence_floor_weight():
    rows = [row(True, 50, "insufficient_data", 0)]
    assert summarize(rows)["overall_dvi"] == 50
