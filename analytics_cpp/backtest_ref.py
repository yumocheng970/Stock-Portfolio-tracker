"""C1: reference backtester for a moving-average crossover (one ticker, long/flat).

Pure functions, no DB or file IO, plain loops over days. The C++ version (C2)
must copy every rule here step for step:

- SMA_w[t]: undefined (NaN) for t < w-1; otherwise a FRESH sum
  s = 0.0; for k = t-w+1 .. t: s = s + close[k]; then s / w.
- Signal at close t: 1 if t >= long-1 and SMA_short[t] > SMA_long[t] (strict),
  else 0 (warm-up = flat).
- Position on day t (set at the open): pos[0] = 0, pos[t] = sig[t-1].
  The last day's signal is never executed.
- Window: t0 = start (default long), days t0..T-1, N = T - t0 returns.
  The day before t0 counts as flat, so pos[t0] = 1 is an entry at open[t0].
- Daily return r[t] (c = cost_bps / 10000), evaluated left to right:
    entry 0->1: close[t] / open[t] - 1.0 - c
    hold  1->1: close[t] / close[t-1] - 1.0
    exit  1->0: open[t] / close[t-1] - 1.0 - c
    flat  0->0: 0.0
- Equity: E = 1.0 at the open of t0; E = E * (1.0 + r[t]) at each window close.
  An open position at the end is marked at the last close (no exit, no cost).
- Buy-and-hold: the same return code with pos = 1 on every window day.

Sums are explicit loops: Python 3.12's built-in sum() uses compensated
summation for floats, which C++ would not reproduce.
"""
import math
import operator
from dataclasses import dataclass

import numpy as np

TRADING_DAYS = 252.0


@dataclass
class Result:
    sma_short: np.ndarray    # [T], NaN during warm-up
    sma_long: np.ndarray     # [T], NaN during warm-up
    signal: np.ndarray       # [T] int 0/1, decided at each close
    position: np.ndarray     # [T] int 0/1, held during each day
    daily_ret: np.ndarray    # [N] strategy returns, window days t0..T-1
    equity: np.ndarray       # [N] equity at each window close (start 1.0)
    t0: int                  # first window day
    metrics: dict            # strategy metrics
    bh_metrics: dict         # buy-and-hold metrics over the same window


def sma(close, w):
    """Simple moving average: a fresh sum for every day (no rolling sum)."""
    out = [math.nan] * len(close)
    for t in range(w - 1, len(close)):
        s = 0.0
        for k in range(t - w + 1, t + 1):
            s = s + close[k]
        out[t] = s / w
    return out


def signals(sma_s, sma_l, long):
    """1 = long after this close, 0 = flat. Undefined SMA (warm-up) -> 0."""
    sig = [0] * len(sma_s)
    for t in range(long - 1, len(sma_s)):
        if sma_s[t] > sma_l[t]:
            sig[t] = 1
    return sig


def positions(sig):
    """Yesterday's signal is executed at today's open."""
    pos = [0] * len(sig)
    for t in range(1, len(sig)):
        pos[t] = sig[t - 1]
    return pos


def window_returns(open_, close, pos, t0, c):
    """Daily returns for days t0..T-1 (the day before t0 counts as flat)."""
    r = []
    for t in range(t0, len(close)):
        prev = pos[t - 1] if t > t0 else 0
        now = pos[t]
        if prev == 0 and now == 1:      # entry at the open, marked at the close
            r.append(close[t] / open_[t] - 1.0 - c)
        elif prev == 1 and now == 1:    # hold
            r.append(close[t] / close[t - 1] - 1.0)
        elif prev == 1 and now == 0:    # exit at the open
            r.append(open_[t] / close[t - 1] - 1.0 - c)
        else:                           # flat
            r.append(0.0)
    return r


def equity_curve(r):
    """Equity at each close, starting from 1.0 before the first return."""
    e = 1.0
    curve = []
    for x in r:
        e = e * (1.0 + x)
        curve.append(e)
    return curve


def compute_metrics(r, equity, trades):
    """Total, annualized, Sharpe (rf = 0, ddof = 1), max drawdown, trades."""
    n = len(r)
    e_final = equity[-1]

    if n < 2:
        sharpe = 0.0
    else:
        s = 0.0
        for x in r:
            s = s + x
        mean = s / n
        ss = 0.0
        for x in r:
            ss = ss + (x - mean) * (x - mean)
        std = math.sqrt(ss / (n - 1))
        sharpe = 0.0 if std == 0.0 else mean / std * math.sqrt(TRADING_DAYS)

    peak = 1.0                          # the starting capital counts as a peak
    max_dd = 0.0
    for e in equity:
        if e > peak:
            peak = e
        dd = 1.0 - e / peak
        if dd > max_dd:
            max_dd = dd

    return {
        "total_return": e_final - 1.0,
        "annualized": math.pow(e_final, TRADING_DAYS / n) - 1.0,
        "sharpe": sharpe,
        "max_drawdown": max_dd,
        "trades": trades,
        "n_days": n,
    }


def count_entries(pos, t0):
    """Entries (0 -> 1) inside the window; the day before t0 counts as flat."""
    trades = 0
    for t in range(t0, len(pos)):
        prev = pos[t - 1] if t > t0 else 0
        if prev == 0 and pos[t] == 1:
            trades += 1
    return trades


def _check_prices(name, values):
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be 1-D")
    for x in arr.tolist():
        if not x > 0:                   # also catches NaN
            raise ValueError(f"{name} must be positive numbers without NaN")
    return arr.tolist()


def backtest(open_, close, short, long, cost_bps=0.0, start=None):
    """Run the crossover strategy and buy-and-hold over days start..T-1."""
    short = operator.index(short)       # ints only (TypeError for 2.5)
    long = operator.index(long)
    open_ = _check_prices("open", open_)
    close = _check_prices("close", close)
    T = len(close)
    if len(open_) != T:
        raise ValueError("open and close must have the same length")
    if short < 1:
        raise ValueError("short must be >= 1")
    if short >= long:
        raise ValueError("short must be < long")
    if T < long + 1:
        raise ValueError(f"need at least long + 1 = {long + 1} days, got {T}")
    t0 = long if start is None else operator.index(start)
    if t0 < long:
        raise ValueError(f"start must be >= long ({long})")
    if t0 > T - 1:
        raise ValueError(f"start must be <= T - 1 ({T - 1})")
    if not cost_bps >= 0:               # also catches NaN
        raise ValueError("cost_bps must be >= 0")
    c = cost_bps / 10000.0

    sma_s = sma(close, short)
    sma_l = sma(close, long)
    sig = signals(sma_s, sma_l, long)
    pos = positions(sig)

    r = window_returns(open_, close, pos, t0, c)
    equity = equity_curve(r)
    metrics = compute_metrics(r, equity, count_entries(pos, t0))

    bh_pos = [1] * T                    # always long; entry at open[t0]
    bh_r = window_returns(open_, close, bh_pos, t0, c)
    bh_metrics = compute_metrics(bh_r, equity_curve(bh_r), count_entries(bh_pos, t0))

    return Result(
        sma_short=np.array(sma_s), sma_long=np.array(sma_l),
        signal=np.array(sig), position=np.array(pos),
        daily_ret=np.array(r), equity=np.array(equity),
        t0=t0, metrics=metrics, bh_metrics=bh_metrics,
    )
