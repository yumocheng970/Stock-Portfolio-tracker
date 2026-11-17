"""C3: the parameter-sweep grid. The ONE place that defines it.

Every sweep version (sweep_ref, sweep_numpy, the C++ sweep), the tests and
bench_sweep take their pairs, start and cost from here, so they all score
exactly the same (short, long) pairs in exactly the same order.

Pair order: `for s in shorts: for l in longs: if s < l`, so pair p is
(pair_short[p], pair_long[p]). Output arrays are [stock, pair].
"""
import numpy as np

SHORTS_FULL = range(5, 101)      # 5..100 step 1  (96 values)
LONGS_FULL = range(50, 301)      # 50..300 step 1 (251 values)
BENCH_STEP = 5                   # benchmark grid: every 5th value of both ranges
SMALL_SHORTS = (5, 20, 50)       # step-1 test grid (vs backtest_ref.backtest)
SMALL_LONGS = (50, 100, 300)

START = 300                      # same window (days 300..T-1) for every pair
COST_BPS = 0.0

METRIC_FLOATS = ("total_return", "annualized", "sharpe", "max_drawdown")
METRIC_INTS = ("trades", "n_days")
METRICS = METRIC_FLOATS + METRIC_INTS


def pairs(shorts, longs):
    """All (short, long) with short < long, as two int64 arrays of length P."""
    pair_short = []
    pair_long = []
    for s in shorts:
        for l in longs:
            if s < l:
                pair_short.append(s)
                pair_long.append(l)
    return np.array(pair_short, dtype=np.int64), np.array(pair_long, dtype=np.int64)


def full_pairs():
    return pairs(SHORTS_FULL, LONGS_FULL)


def bench_pairs():
    return pairs(SHORTS_FULL[::BENCH_STEP], LONGS_FULL[::BENCH_STEP])


def small_pairs():
    return pairs(SMALL_SHORTS, SMALL_LONGS)


def stock_arrays(cache):
    """The non-benchmark tickers and their open / close as contiguous [T, N] arrays."""
    stocks = ~cache["is_benchmark"]
    tickers = cache["tickers"][stocks]
    open_ = np.ascontiguousarray(cache["open"][:, stocks])
    close = np.ascontiguousarray(cache["close"][:, stocks])
    return tickers, open_, close
