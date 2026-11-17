"""C3 version 1: pure-Python parameter sweep (the reference for C3).

For each stock: compute the SMA of every needed window ONCE (shared-prefix
fresh sums, see sma_shared), then run every (short, long) pair with C1's own
helper functions from backtest_ref (signals, positions, window_returns,
equity_curve, count_entries, compute_metrics), unchanged.
Only the strategy metrics are computed (no buy-and-hold).

Input: open / close [T, N] (N stocks), pair_short / pair_long [P] from
sweep_grid, start, cost_bps. Output: dict of [N, P] arrays, float64 for
METRIC_FLOATS and int64 for METRIC_INTS.
"""
import math
import operator

import numpy as np

from analytics_cpp import backtest_ref
from analytics_cpp.sweep_grid import METRIC_FLOATS, METRIC_INTS, METRICS


def sma_shared(close, windows):
    """{w: SMA_w} for every w in windows, bit for bit equal to backtest_ref.sma(close, w).

    backtest_ref.sma adds close[a], close[a+1], ..., close[a+w-1] to s = 0.0
    (a = t-w+1), then divides by w. For a fixed start a, the first w-1 of those
    additions are exactly the sum for window w-1. So one pass is enough:
    s[a] holds the sum of the first L prices from a; step L adds close[a+L-1].
    When L is a wanted window, SMA_L[a+L-1] = s[a] / L. Each value gets the
    same additions in the same order, then the same division: the same bits.
    """
    T = len(close)
    wanted = set(windows)
    out = {}
    s = [0.0] * T
    for L in range(1, max(wanted) + 1):
        for a in range(T - L + 1):
            s[a] = s[a] + close[a + L - 1]
        if L in wanted:
            sma = [math.nan] * T             # undefined (NaN) for t < L-1, as in C1
            for a in range(T - L + 1):
                sma[a + L - 1] = s[a] / L
            out[L] = sma
    return out


def check_shapes(open_, close, pair_short, pair_long, start):
    """Shapes and int arguments. Returns (open, close, shorts, longs, start)."""
    open_ = np.asarray(open_, dtype=np.float64)
    close = np.asarray(close, dtype=np.float64)
    if open_.ndim != 2 or close.ndim != 2:
        raise ValueError("open and close must be 2-D [T, N]")
    if open_.shape != close.shape:
        raise ValueError("open and close must have the same shape")
    if close.shape[1] < 1:
        raise ValueError("need at least one stock")

    shorts = [operator.index(s) for s in pair_short]     # ints only (TypeError for 2.5)
    longs = [operator.index(l) for l in pair_long]
    if len(shorts) != len(longs):
        raise ValueError("pair_short and pair_long must have the same length")
    if len(shorts) < 1:
        raise ValueError("need at least one pair")
    start = operator.index(start)
    return open_, close, shorts, longs, start


def check_windows(shorts, longs, T, start):
    """backtest_ref.backtest's window / start checks, pair by pair in grid order."""
    for short, long in zip(shorts, longs):
        if short < 1:
            raise ValueError("short must be >= 1")
        if short >= long:
            raise ValueError("short must be < long")
        if T < long + 1:
            raise ValueError(f"need at least long + 1 = {long + 1} days, got {T}")
        if start < long:
            raise ValueError(f"start must be >= long ({long})")
        if start > T - 1:
            raise ValueError(f"start must be <= T - 1 ({T - 1})")


def check_cost(cost_bps):
    """Returns c = cost_bps / 10000."""
    if not cost_bps >= 0:                   # also catches NaN
        raise ValueError("cost_bps must be >= 0")
    return cost_bps / 10000.0


def check_inputs(open_, close, pair_short, pair_long, start, cost_bps):
    """The checks of backtest_ref.backtest for every pair, in the same order and
    with the same messages (prices first, then windows, start, cost).
    Returns (open columns, close columns, shorts, longs, start, c)."""
    open_, close, shorts, longs, start = check_shapes(open_, close, pair_short, pair_long, start)
    N = close.shape[1]
    # Columns as lists of Python floats; _check_prices rejects NaN and <= 0.
    open_cols = [backtest_ref._check_prices("open", open_[:, j]) for j in range(N)]
    close_cols = [backtest_ref._check_prices("close", close[:, j]) for j in range(N)]
    check_windows(shorts, longs, close.shape[0], start)
    return open_cols, close_cols, shorts, longs, start, check_cost(cost_bps)


def sweep(open_, close, pair_short, pair_long, start, cost_bps=0.0):
    """Strategy metrics of every (stock, pair): dict of [N, P] arrays."""
    open_cols, close_cols, shorts, longs, t0, c = check_inputs(
        open_, close, pair_short, pair_long, start, cost_bps)
    N, P = len(close_cols), len(shorts)
    out = {key: np.empty((N, P), dtype=np.float64) for key in METRIC_FLOATS}
    out.update({key: np.empty((N, P), dtype=np.int64) for key in METRIC_INTS})
    windows = set(shorts) | set(longs)

    for j in range(N):
        o, cl = open_cols[j], close_cols[j]
        smas = sma_shared(cl, windows)
        for p in range(P):
            short, long = shorts[p], longs[p]
            pos = backtest_ref.positions(backtest_ref.signals(smas[short], smas[long], long))
            r = backtest_ref.window_returns(o, cl, pos, t0, c)
            m = backtest_ref.compute_metrics(r, backtest_ref.equity_curve(r),
                                             backtest_ref.count_entries(pos, t0))
            for key in METRICS:
                out[key][j, p] = m[key]
    return out
