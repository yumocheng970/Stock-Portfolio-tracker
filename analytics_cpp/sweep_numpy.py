"""C3 version 2: vectorized NumPy parameter sweep, bit for bit equal to sweep_ref.

Same algorithm as sweep_ref (shared-prefix SMA, then C1's per-pair rules),
written with whole-array operations. Every output value goes through the
same IEEE-754 operations in the same order as in C1, because only these are
used:
- elementwise float64 ufuncs (+ - * / sqrt, >, np.where): each element is
  rounded once, exactly like one Python float operation (SIMD does not change
  the result of an elementwise operation);
- ufunc.accumulate (add, multiply, fmax): strictly sequential along the day
  axis, like C1's loops;
- integer counting (count_nonzero), which is exact in any order.
No reductions (np.sum / mean / std / dot use pairwise or reordered sums).

Batch: one (stock, long window) at a time, all shorts of that long at once:
arrays [k shorts, D window days], days on the contiguous last axis.
On the full grid it was within ~2% of the fastest bitwise-equal shape
measured (fixed chunks of 64 gathered (pair, stock) rows; the min/max ranges
overlap, so the gap is run-to-run noise). It is kept because it needs no
gathers. Also measured: per long for all stocks at once ([k, N, D]) and
other chunk sizes, all slower. The cause of the slower shapes was not
investigated.
Timings: results/bench_sweep.md (python -m analytics_cpp.bench_sweep --batch-shapes).
"""
import math

import numpy as np

from analytics_cpp import backtest_ref, sweep_ref
from analytics_cpp.sweep_grid import METRIC_FLOATS, METRIC_INTS


def sma_window_days(close_t, windows, t0):
    """SMA of each window on days t0-1 .. T-2 (the days whose signal becomes a
    window position): {w: [N, D]}. close_t is [N, T].

    Shared-prefix fresh sum, as sweep_ref.sma_shared but over all stocks at once:
    s[:, a] = close[a] + ... + close[a+L-1] (increasing order), so SMA_L on day t
    is s[:, t-L+1] / L. For days t0-1 .. T-2 that is s[:, t0-L : T-L].
    """
    N, T = close_t.shape
    wanted = set(windows)
    out = {}
    s = np.zeros((N, T))
    for L in range(1, max(wanted) + 1):
        M = T - L + 1
        s = s[:, :M] + close_t[:, L - 1:L - 1 + M]   # one more price for every start a
        if L in wanted:
            out[L] = s[:, t0 - L:T - L] / L
    return out


def candidate_returns(open_t, close_t, t0, c):
    """C1's three return expressions for every window day t0..T-1: [N, D] each.
    They do not depend on the pair, so they are computed once per stock."""
    o, cl, prev_cl = open_t[:, t0:], close_t[:, t0:], close_t[:, t0 - 1:-1]
    entry = cl / o - 1.0 - c            # 0 -> 1
    hold = cl / prev_cl - 1.0           # 1 -> 1
    exit_ = o / prev_cl - 1.0 - c       # 1 -> 0
    return entry, hold, exit_


def batch_metrics(sig, entry_r, hold_r, exit_r):
    """Metrics for a batch of backtests. sig: bool [..., D], the signal decided
    at the close BEFORE each window day, i.e. the position held that day.
    entry_r / hold_r / exit_r broadcast against sig. Returns e_final, sharpe,
    max_dd, trades, each [...] (annualized is done per scalar later)."""
    n = sig.shape[-1]
    pos = sig
    prev = np.zeros_like(pos)                      # the day before t0 counts as flat
    prev[..., 1:] = pos[..., :-1]

    # r: hold if 1->1, entry if 0->1, exit if 1->0, 0.0 if 0->0 (as window_returns)
    r = np.where(pos, np.where(prev, hold_r, entry_r), np.where(prev, exit_r, 0.0))
    trades = np.count_nonzero(pos & ~prev, axis=-1)

    # equity: e = 1.0; e = e * (1.0 + x). The first value 1.0 * (1.0 + r0) == 1.0 + r0
    # exactly, so accumulate (out[0] = a[0], out[i] = out[i-1] * a[i]) is the same.
    equity = np.multiply.accumulate(1.0 + r, axis=-1)

    if n < 2:
        sharpe = np.zeros(sig.shape[:-1])
    else:
        # s = 0.0; s = s + x. accumulate starts from r0 instead of 0.0 + r0: these differ
        # only for r0 = -0.0, so r0 is replaced by 0.0 + r0 first. That changes nothing
        # else: r is used below only in (r - mean) * (r - mean), where the sign of a zero
        # disappears in the square, and equity was computed above.
        r[..., 0] = 0.0 + r[..., 0]
        mean = np.add.accumulate(r, axis=-1)[..., -1] / n
        dev = r - mean[..., None]
        # ss = 0.0 + sq0 + ...: sq0 >= +0.0, so 0.0 + sq0 == sq0 and accumulate is exact.
        ss = np.add.accumulate(dev * dev, axis=-1)[..., -1]
        std = np.sqrt(ss / (n - 1))
        with np.errstate(divide="ignore", invalid="ignore"):
            sharpe = np.where(std == 0.0, 0.0, mean / std * math.sqrt(backtest_ref.TRADING_DAYS))

    # peak: starts at 1.0; "if e > peak: peak = e" ignores NaN, like fmax.
    peak = np.fmax(1.0, np.fmax.accumulate(equity, axis=-1))
    dd = 1.0 - equity / peak
    # max_dd: starts at 0.0; "if dd > max_dd" ignores NaN, like fmax.
    max_dd = np.fmax(0.0, np.fmax.accumulate(dd, axis=-1)[..., -1])
    return equity[..., -1], sharpe, max_dd, trades


def sweep(open_, close, pair_short, pair_long, start, cost_bps=0.0):
    """Strategy metrics of every (stock, pair): dict of [N, P] arrays (as sweep_ref)."""
    open_, close, shorts, longs, t0 = sweep_ref.check_shapes(open_, close, pair_short, pair_long, start)
    if not np.all(open_ > 0):           # same checks and order as sweep_ref (NaN fails > 0)
        raise ValueError("open must be positive numbers without NaN")
    if not np.all(close > 0):
        raise ValueError("close must be positive numbers without NaN")
    T, N = close.shape
    sweep_ref.check_windows(shorts, longs, T, t0)
    c = sweep_ref.check_cost(cost_bps)
    P, n = len(shorts), T - t0

    # Python floats give inf / NaN silently (e.g. with an +inf price); so does this.
    with np.errstate(over="ignore", invalid="ignore"):
        return _sweep(open_, close, shorts, longs, t0, c, N, P, n)


def _sweep(open_, close, shorts, longs, t0, c, N, P, n):
    open_t, close_t = np.ascontiguousarray(open_.T), np.ascontiguousarray(close.T)   # [N, T]
    smas = sma_window_days(close_t, set(shorts) | set(longs), t0)
    entry_r, hold_r, exit_r = candidate_returns(open_t, close_t, t0, c)

    e_final = np.empty((N, P))
    out = {"sharpe": np.empty((N, P)), "max_drawdown": np.empty((N, P)),
           "trades": np.empty((N, P), dtype=np.int64)}
    short_arr, long_arr = np.array(shorts), np.array(longs)
    for long in sorted(set(longs)):
        cols = np.flatnonzero(long_arr == long)                      # pairs with this long
        batch_shorts = short_arr[cols].tolist()
        for j in range(N):
            sma_s = np.stack([smas[s][j] for s in batch_shorts])     # [k, D]
            sig = sma_s > smas[long][j]                              # strict, as C1
            ef, sharpe, max_dd, trades = batch_metrics(sig, entry_r[j], hold_r[j], exit_r[j])
            e_final[j, cols] = ef
            out["sharpe"][j, cols] = sharpe
            out["max_drawdown"][j, cols] = max_dd
            out["trades"][j, cols] = trades

    out["total_return"] = e_final - 1.0
    exponent = backtest_ref.TRADING_DAYS / n                         # a Python float, as in C1
    out["annualized"] = np.array([math.pow(e, exponent) - 1.0 for e in e_final.ravel().tolist()],
                                 dtype=np.float64).reshape(N, P)
    out["n_days"] = np.full((N, P), n, dtype=np.int64)
    return {key: out[key] for key in METRIC_FLOATS + METRIC_INTS}
