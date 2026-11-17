"""C3 sweep tests.

Step 1: the grid, the shared-prefix SMA and sweep_ref against C1
(backtest_ref), bit for bit. Floats are compared as 64-bit patterns
(view(np.uint64)), so NaN positions and -0.0 vs 0.0 count too; ints exactly.
Real-cache tests skip if prices.npz is missing (python -m analytics_cpp.build_cache).
"""
import math
import re

import numpy as np
import pytest

from analytics_cpp import backtest_ref, prices_cache, sweep_grid, sweep_ref
from analytics_cpp.sweep_grid import METRIC_FLOATS, METRIC_INTS
from analytics_cpp.tests.test_backtest_ref import CLOSE, OPEN


def float_bits(x):
    return np.asarray(x, dtype=np.float64).view(np.uint64)


def assert_same_bits(label, a, b):
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    assert a.shape == b.shape, label
    differ = np.flatnonzero(float_bits(a) != float_bits(b))
    if len(differ):
        i = differ[0]
        pytest.fail(f"{label}: {len(differ)} values differ, first at [{i}]: {a.flat[i]!r} vs {b.flat[i]!r}")


def assert_matches_backtest(out, open_, close, pair_short, pair_long, start, cost_bps, label=""):
    """Every (stock, pair) of a sweep output == backtest_ref.backtest(...).metrics."""
    N = close.shape[1]
    for key in METRIC_FLOATS:
        assert out[key].dtype == np.float64 and out[key].shape == (N, len(pair_short)), key
    for key in METRIC_INTS:
        assert out[key].dtype == np.int64 and out[key].shape == (N, len(pair_short)), key
    for j in range(N):
        for p, (s, l) in enumerate(zip(pair_short, pair_long)):
            m = backtest_ref.backtest(open_[:, j], close[:, j], int(s), int(l), cost_bps, start).metrics
            where = f"{label} stock {j} short={s} long={l}"
            for key in METRIC_FLOATS:
                assert float_bits(out[key][j, p]) == float_bits(m[key]), \
                    f"{where} {key}: sweep {out[key][j, p]!r} vs backtest {m[key]!r}"
            for key in METRIC_INTS:
                assert out[key][j, p] == m[key], f"{where} {key}"


@pytest.fixture(scope="module")
def stocks():
    if not prices_cache.DEFAULT_PATH.exists():
        pytest.skip("run build_cache first (python -m analytics_cpp.build_cache)")
    return sweep_grid.stock_arrays(prices_cache.load())


# --- the grid -----------------------------------------------------------------

@pytest.mark.parametrize("make, n_pairs, windows", [
    (sweep_grid.full_pairs, 22770, 296),
    (sweep_grid.bench_pairs, 954, 60),
    (sweep_grid.small_pairs, 8, 5),
])
def test_grid_sizes(make, n_pairs, windows):
    pair_short, pair_long = make()
    assert pair_short.dtype == pair_long.dtype == np.int64
    assert len(pair_short) == len(pair_long) == n_pairs
    assert np.all(pair_short < pair_long)
    assert len(set(pair_short.tolist()) | set(pair_long.tolist())) == windows
    order = list(zip(pair_short.tolist(), pair_long.tolist()))
    assert order == sorted(order)          # short-major, then long


def test_bench_grid_values():
    pair_short, pair_long = sweep_grid.bench_pairs()
    assert sorted(set(pair_short.tolist())) == list(range(5, 101, 5))
    assert sorted(set(pair_long.tolist())) == list(range(50, 301, 5))


def test_stock_arrays(stocks):
    tickers, open_, close = stocks
    assert len(tickers) == 25 and "^GSPC" not in tickers.tolist()
    assert open_.shape == close.shape and close.shape[1] == 25
    assert open_.flags["C_CONTIGUOUS"] and close.flags["C_CONTIGUOUS"]


# --- shared-prefix SMA == C1's per-window fresh sum ---------------------------

def test_sma_shared_hand_series():
    smas = sweep_ref.sma_shared([float(x) for x in CLOSE], [1, 2, 3, 10])
    for w, values in smas.items():
        assert_same_bits(f"w={w}", values, backtest_ref.sma([float(x) for x in CLOSE], w))


def test_sma_shared_all_windows_real_cache(stocks):
    """Every window 5..300, every stock: bitwise equal to backtest_ref.sma (about 30 s)."""
    _, _, close = stocks
    windows = range(5, 301)
    for j in range(close.shape[1]):
        col = close[:, j].tolist()
        smas = sweep_ref.sma_shared(col, windows)
        assert sorted(smas) == list(windows)
        for w in windows:
            assert_same_bits(f"stock {j} w={w}", smas[w], backtest_ref.sma(col, w))


# --- sweep_ref == backtest_ref.backtest, pair by pair -------------------------

def random_stocks(seed, T, N):
    """N random walks rounded to cents, open within +-2 % of the close: [T, N]."""
    rng = np.random.default_rng(seed)
    close = np.round(100.0 * np.cumprod(1.0 + rng.uniform(-0.03, 0.03, (T, N)), axis=0), 2)
    open_ = np.round(close * (1.0 + rng.uniform(-0.02, 0.02, (T, N))), 2)
    return open_, close


@pytest.mark.parametrize("start, cost_bps", [(20, 0.0), (20, 10.0), (35, 2.5), (59, 50.0)])
def test_random_stocks_match_backtest(start, cost_bps):
    open_, close = random_stocks(7, 60, 3)
    pair_short, pair_long = sweep_grid.pairs([1, 2, 5, 10], [3, 10, 20])
    out = sweep_ref.sweep(open_, close, pair_short, pair_long, start, cost_bps)
    assert_matches_backtest(out, open_, close, pair_short, pair_long, start, cost_bps,
                            label=f"start={start} cost={cost_bps}")


def test_small_grid_real_cache_matches_backtest(stocks):
    _, open_, close = stocks
    pair_short, pair_long = sweep_grid.small_pairs()
    out = sweep_ref.sweep(open_, close, pair_short, pair_long, sweep_grid.START, sweep_grid.COST_BPS)
    assert_matches_backtest(out, open_, close, pair_short, pair_long,
                            sweep_grid.START, sweep_grid.COST_BPS, label="small grid")
    assert np.all(out["n_days"] == close.shape[0] - sweep_grid.START)


def test_inputs_unchanged():
    open_, close = random_stocks(8, 40, 2)
    before = (open_.copy(), close.copy())
    sweep_ref.sweep(open_, close, *sweep_grid.pairs([2, 3], [5, 10]), 12, 5.0)
    assert_same_bits("open", open_, before[0])
    assert_same_bits("close", close, before[1])


# --- invalid input: the same exception (and message) as backtest_ref ---------

HAND_OPEN = np.array([OPEN], dtype=np.float64).T     # [10, 1]
HAND_CLOSE = np.array([CLOSE], dtype=np.float64).T


@pytest.mark.parametrize("short, long, start, cost_bps", [
    (3, 3, 3, 0.0),           # short == long
    (5, 3, 5, 0.0),           # short > long
    (0, 3, 3, 0.0),           # short < 1
    (2, 3, 2, 0.0),           # start < long
    (2, 3, 10, 0.0),          # start > T - 1
    (2, 3, 3, -1.0),
    (2, 3, 3, math.nan),
    (2, 10, 10, 0.0),         # T = 10 < long + 1
])
def test_invalid_arguments_like_backtest(short, long, start, cost_bps):
    with pytest.raises(ValueError) as expected:
        backtest_ref.backtest(OPEN, CLOSE, short, long, cost_bps, start)
    with pytest.raises(ValueError, match="^" + re.escape(str(expected.value)) + "$"):
        sweep_ref.sweep(HAND_OPEN, HAND_CLOSE, [short], [long], start, cost_bps)


def test_one_bad_pair_rejects_the_whole_grid():
    with pytest.raises(ValueError, match="short must be < long"):
        sweep_ref.sweep(HAND_OPEN, HAND_CLOSE, [2, 4], [3, 3], 3)


@pytest.mark.parametrize("bad, value", [("close", math.nan), ("open", 0.0), ("open", -1.0)])
def test_invalid_prices(bad, value):
    open_, close = HAND_OPEN.copy(), HAND_CLOSE.copy()
    (close if bad == "close" else open_)[9, 0] = value
    with pytest.raises(ValueError, match=f"{bad} must be positive numbers without NaN"):
        sweep_ref.sweep(open_, close, [2], [3], 3)


@pytest.mark.parametrize("open_, close, pair_short, pair_long, message", [
    (OPEN, CLOSE, [2], [3], "must be 2-D"),
    (HAND_OPEN[:-1], HAND_CLOSE, [2], [3], "same shape"),
    (HAND_OPEN, HAND_CLOSE, [2, 2], [3], "same length"),
    (HAND_OPEN, HAND_CLOSE, [], [], "at least one pair"),
    (np.empty((10, 0)), np.empty((10, 0)), [2], [3], "at least one stock"),
])
def test_invalid_shapes(open_, close, pair_short, pair_long, message):
    with pytest.raises(ValueError, match=message):
        sweep_ref.sweep(open_, close, pair_short, pair_long, 3)


def test_float_window_is_type_error():
    with pytest.raises(TypeError):
        sweep_ref.sweep(HAND_OPEN, HAND_CLOSE, [2.5], [3], 3)


def test_pow_errors_like_backtest():
    # start = 5: N = 5 -> exponent 50.4; equity < 0 with c = 2 (same case as the C2 tests)
    with pytest.raises(ValueError):
        backtest_ref.backtest(OPEN, CLOSE, 2, 3, cost_bps=20000, start=5)
    with pytest.raises(ValueError, match="math domain error"):
        sweep_ref.sweep(HAND_OPEN, HAND_CLOSE, [2], [3], 5, 20000)
    # N = 7 -> exponent 36 (an integer): a valid number, the same bits
    out = sweep_ref.sweep(HAND_OPEN, HAND_CLOSE, [2], [3], 3, 20000)
    assert_matches_backtest(out, HAND_OPEN, HAND_CLOSE, [2], [3], 3, 20000, label="pow")
