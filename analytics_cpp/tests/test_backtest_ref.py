"""Tests for backtest_ref (C1). Expected numbers are worked out by hand below."""
import math
import random

import numpy as np
import pytest

from analytics_cpp.backtest_ref import backtest

TOL = 1e-12
nan = math.nan

# ---------------------------------------------------------------------------
# Hand series: 10 days (t = 0..9), short = 2, long = 3, start = long = 3.
#
#  t   open   close   SMA2 = mean of 2   SMA3 = mean of 3     sig     pos = sig[t-1]
#  0   10     10      -                  -                    0       0
#  1   10.5   11      (10+11)/2  = 10.5  -                    0       0
#  2   11.5   12      (11+12)/2  = 11.5  (10+11+12)/3 = 11    1 (11.5 > 11)      0
#  3   12.5   11      (12+11)/2  = 11.5  (11+12+11)/3 = 11.33 1 (11.5 > 11.33)   1
#  4   10.5   10      (11+10)/2  = 10.5  (12+11+10)/3 = 11    0 (10.5 < 11)      1
#  5   10.5   11      (10+11)/2  = 10.5  (11+10+11)/3 = 10.67 0 (10.5 < 10.67)   0
#  6   11     12      (11+12)/2  = 11.5  (10+11+12)/3 = 11    1 (11.5 > 11)      0
#  7   12.5   13      (12+13)/2  = 12.5  (11+12+13)/3 = 12    1 (12.5 > 12)      1
#  8   12.5   12      (13+12)/2  = 12.5  (12+13+12)/3 = 12.33 1 (12.5 > 12.33)   1
#  9   11.5   11      (12+11)/2  = 11.5  (13+12+11)/3 = 12    0 (11.5 < 12)      1
#  sig[9] = 0 is the last day's signal: never executed (pos[9] = 1 stays open).
#
# Window t0 = 3 .. 9, N = 7 returns. Day 2 counts as flat.
#  t  prev->pos  case   r[t]                          equity = E * (1 + r)
#  3   0 -> 1    entry  close/open - 1 = 11/12.5 - 1 = -0.12   0.88
#  4   1 -> 1    hold   10/11 - 1          = -1/11            0.88 * 10/11 = 0.80
#  5   1 -> 0    exit   open5/close4 - 1   = 10.5/10 - 1 = 0.05   0.80 * 1.05 = 0.84
#  6   0 -> 0    flat   0                                     0.84
#  7   0 -> 1    entry  13/12.5 - 1        = 0.04             0.84 * 1.04 = 0.8736
#  8   1 -> 1    hold   12/13 - 1          = -1/13            0.8736 * 12/13 = 0.8064
#  9   1 -> 1    hold   11/12 - 1          = -1/12            0.8064 * 11/12 = 0.7392
#
# Metrics:
#  total_return = 0.7392 - 1 = -0.2608
#  annualized   = 0.7392 ** (252/7) - 1 = 0.7392 ** 36 - 1 = -0.99998114482812295...
#  sharpe       = mean / std(ddof=1) * sqrt(252) over the 7 returns
#                 = -9.27889842258832225... (computed with exact fractions + 40-digit decimals)
#  max_drawdown = equity never goes above the start 1.0, so peak = 1.0 and the
#                 deepest point is 0.7392 -> 1 - 0.7392 = 0.2608
#  trades       = entries on days 3 and 7 = 2
#
# Buy-and-hold, same window: entry at open[3] = 12.5, then hold to close[9] = 11.
#  equity = 11/12.5 * (10/11 * 11/10 * 12/11 * 13/12 * 12/13 * 11/12) = 0.88 * 1 = 0.88
#  total_return = -0.12, trades = 1
#  equity: 0.88, 0.80, 0.88, 0.96, 1.04, 0.96, 0.88 -> peak 1.0 (start) until t7, then 1.04
#  drawdowns: 0.12, 0.20, 0.12, 0.04, 0, 1 - 0.96/1.04, 1 - 0.88/1.04 = 2/13 -> max 0.20
# ---------------------------------------------------------------------------
OPEN = [10, 10.5, 11.5, 12.5, 10.5, 10.5, 11, 12.5, 12.5, 11.5]
CLOSE = [10, 11, 12, 11, 10, 11, 12, 13, 12, 11]


def test_hand_series():
    res = backtest(OPEN, CLOSE, short=2, long=3)

    np.testing.assert_allclose(
        res.sma_short, [nan, 10.5, 11.5, 11.5, 10.5, 10.5, 11.5, 12.5, 12.5, 11.5],
        rtol=0, atol=TOL)
    np.testing.assert_allclose(
        res.sma_long, [nan, nan, 11, 34 / 3, 11, 32 / 3, 11, 12, 37 / 3, 12],
        rtol=0, atol=TOL)
    assert res.signal.tolist() == [0, 0, 1, 1, 0, 0, 1, 1, 1, 0]
    assert res.position.tolist() == [0, 0, 0, 1, 1, 0, 0, 1, 1, 1]
    assert res.t0 == 3

    np.testing.assert_allclose(
        res.daily_ret, [-0.12, -1 / 11, 0.05, 0.0, 0.04, -1 / 13, -1 / 12], rtol=0, atol=TOL)
    np.testing.assert_allclose(
        res.equity, [0.88, 0.80, 0.84, 0.84, 0.8736, 0.8064, 0.7392], rtol=0, atol=TOL)

    m = res.metrics
    assert m["total_return"] == pytest.approx(-0.2608, abs=TOL)
    assert m["annualized"] == pytest.approx(-0.99998114482812295, abs=TOL)
    assert m["sharpe"] == pytest.approx(-9.27889842258832225, abs=TOL)
    assert m["max_drawdown"] == pytest.approx(0.2608, abs=TOL)
    assert m["trades"] == 2
    assert m["n_days"] == 7

    bh = res.bh_metrics
    assert bh["total_return"] == pytest.approx(-0.12, abs=TOL)
    assert bh["max_drawdown"] == pytest.approx(0.20, abs=TOL)
    assert bh["trades"] == 1
    assert bh["n_days"] == 7


# Same series with cost_bps = 10 -> c = 0.001, taken off entry and exit days only.
#  r3 = -0.12 - 0.001 = -0.121          equity 0.879
#  r4 = -1/11 (hold, no cost)           0.879 * 10/11        = 0.79909090909...
#  r5 = 0.05 - 0.001 = 0.049            * 1.049              = 0.83824636363...
#  r6 = 0                               0.83824636363...
#  r7 = 0.04 - 0.001 = 0.039            * 1.039              = 0.87093797181...
#  r8 = -1/13, r9 = -1/12               * 12/13 * 11/12      = 0.73694751461538...
#  annualized = E ** 36 - 1 = -0.99998310663729278..., sharpe = -9.40771563868479254...
#  (exact fractions + 40-digit decimals). Positions and trades are unchanged.
def test_hand_series_with_cost():
    res = backtest(OPEN, CLOSE, short=2, long=3, cost_bps=10)
    np.testing.assert_allclose(
        res.daily_ret, [-0.121, -1 / 11, 0.049, 0.0, 0.039, -1 / 13, -1 / 12], rtol=0, atol=TOL)
    final = 0.879 * 10 / 11 * 1.049 * 1.039 * 12 / 13 * 11 / 12
    assert res.equity[-1] == pytest.approx(final, abs=TOL)
    assert res.equity[-1] == pytest.approx(0.7369475146153847, abs=TOL)
    assert res.metrics["annualized"] == pytest.approx(-0.99998310663729278, abs=TOL)
    assert res.metrics["sharpe"] == pytest.approx(-9.40771563868479254, abs=TOL)
    assert res.metrics["trades"] == 2
    assert res.position.tolist() == [0, 0, 0, 1, 1, 0, 0, 1, 1, 1]


# start = 4: pos[4] = 1 but the day before the window counts as flat, so day 4 is
# an ENTRY at open[4] = 10.5: r4 = 10/10.5 - 1 = -1/21. Then exit day 5
# (10.5/10 - 1 = 0.05), flat day 6, entry day 7 ... -> trades = 2, N = 10 - 4 = 6.
# The entry on day 3 is outside the window and isn't counted.
def test_start_after_long():
    res = backtest(OPEN, CLOSE, short=2, long=3, start=4)
    assert res.t0 == 4
    assert res.position.tolist() == [0, 0, 0, 1, 1, 0, 0, 1, 1, 1]  # still all days
    assert len(res.daily_ret) == len(res.equity) == 6
    np.testing.assert_allclose(
        res.daily_ret, [-1 / 21, 0.05, 0.0, 0.04, -1 / 13, -1 / 12], rtol=0, atol=TOL)
    assert res.metrics["trades"] == 2
    assert res.metrics["n_days"] == 6
    # buy-and-hold over the same window: open[4] = 10.5 -> close[9] = 11
    assert res.bh_metrics["total_return"] == pytest.approx(11 / 10.5 - 1, abs=TOL)
    assert res.bh_metrics["n_days"] == 6


# start = 6: window 6..9 (N = 4): flat, entry 7, hold, hold -> trades = 1.
def test_start_drops_earlier_trades():
    res = backtest(OPEN, CLOSE, short=2, long=3, start=6)
    assert len(res.daily_ret) == 4
    np.testing.assert_allclose(res.daily_ret, [0.0, 0.04, -1 / 13, -1 / 12], rtol=0, atol=TOL)
    assert res.metrics["trades"] == 1


def random_series(seed, T):
    rng = random.Random(seed)
    close, open_ = [], []
    price = 100.0
    for _ in range(T):
        open_.append(round(price * (1 + rng.uniform(-0.02, 0.02)), 2))
        price = round(price * (1 + rng.uniform(-0.03, 0.03)), 2)
        close.append(price)
    return open_, close


def test_no_look_ahead():
    """Changing prices after day t must not change positions on days 0..t+1."""
    T, short, long = 80, 3, 8
    open_, close = random_series(1, T)
    base = backtest(open_, close, short, long).position
    rng = random.Random(2)
    for t in [long - 1, 10, 25, 40, 60, T - 2]:
        o2, c2 = list(open_), list(close)
        for k in range(t + 1, T):
            o2[k] = round(rng.uniform(50, 150), 2)
            c2[k] = round(rng.uniform(50, 150), 2)
        changed = backtest(o2, c2, short, long).position
        assert changed[: t + 2].tolist() == base[: t + 2].tolist(), t


def test_constant_prices():
    res = backtest([50.0] * 30, [50.0] * 30, short=3, long=5)
    m = res.metrics
    assert m["total_return"] == 0.0
    assert m["annualized"] == 0.0
    assert m["sharpe"] == 0.0
    assert m["max_drawdown"] == 0.0
    assert m["trades"] == 0
    assert res.position.tolist() == [0] * 30  # SMA_short == SMA_long: strict > fails


def test_rising_series_is_long_after_warmup():
    T, short, long = 40, 3, 7
    close = [100.0 + 1.5 * t for t in range(T)]
    open_ = [c - 0.5 for c in close]
    res = backtest(open_, close, short, long)
    assert res.position[long:].tolist() == [1] * (T - long)
    assert res.metrics["trades"] == 1
    assert res.metrics == res.bh_metrics  # same code path -> exactly equal
    assert res.bh_metrics["total_return"] == pytest.approx(close[-1] / open_[long] - 1, abs=TOL)
    assert res.metrics["max_drawdown"] == 0.0


@pytest.mark.parametrize("kwargs", [
    dict(short=3, long=3),                    # short == long
    dict(short=5, long=3),                    # short > long
    dict(short=0, long=3),                    # short < 1
    dict(short=2, long=3, start=2),           # start < long
    dict(short=2, long=3, start=10),          # start > T - 1
    dict(short=2, long=3, cost_bps=-1),
    dict(short=2, long=10),                   # T = 10 < long + 1
])
def test_invalid_arguments(kwargs):
    with pytest.raises(ValueError):
        backtest(OPEN, CLOSE, **kwargs)


def test_invalid_prices():
    with pytest.raises(ValueError):
        backtest(OPEN, CLOSE[:-1] + [nan], short=2, long=3)
    with pytest.raises(ValueError):
        backtest(OPEN[:-1] + [0.0], CLOSE, short=2, long=3)
    with pytest.raises(ValueError):
        backtest(OPEN[:-1], CLOSE, short=2, long=3)
