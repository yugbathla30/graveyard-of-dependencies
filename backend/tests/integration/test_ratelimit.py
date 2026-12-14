from __future__ import annotations

import pytest

from app.core.ratelimit import TokenBucket


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_burst_then_block_then_refill():
    clk = Clock()
    tb = TokenBucket(3, clock=clk)
    assert [tb.allow("a") for _ in range(4)] == [True, True, True, False]
    assert tb.retry_after("a") == pytest.approx(20.0)
    clk.t += 20
    assert tb.allow("a") is True
    assert tb.allow("a") is False


def test_keys_are_independent_and_capped():
    clk = Clock()
    tb = TokenBucket(1, clock=clk)
    assert tb.allow("a") and not tb.allow("a")
    assert tb.allow("b")


def test_refill_never_exceeds_capacity():
    clk = Clock()
    tb = TokenBucket(2, clock=clk)
    clk.t += 10_000
    assert [tb.allow("x") for _ in range(3)] == [True, True, False]


def test_invalid_rate():
    with pytest.raises(ValueError):
        TokenBucket(0)


def test_prunes_old_keys():
    clk = Clock()
    tb = TokenBucket(5, clock=clk, max_keys=10)
    for i in range(50):
        tb.allow(f"ip{i}")
        clk.t += 100  # everyone refills fully
    assert len(tb._buckets) <= 11
