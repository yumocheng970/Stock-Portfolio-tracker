"""C3 sweep tests.

Step 1: the grid, the shared-prefix SMA and sweep_ref against C1
(backtest_ref), bit for bit.
Step 2: sweep_numpy against sweep_ref, bit for bit (and its SMA against C1).
Step 3: the C++ sweep (_backtest_cpp.sweep) against sweep_ref and C1, bit for
bit, for 1, 2, ... and all threads. If the module is not built, every C++ test
FAILS (never skips) with the build command, like test_cpp_parity.py.
Floats are compared as 64-bit patterns (view(np.uint64)), so NaN positions
and -0.0 vs 0.0 count too; ints exactly (and dtype int64).
Real-cache tests skip if prices.npz is missing (python -m analytics_cpp.build_cache).
"""
import math
import re

import numpy as np
import pytest

from analytics_cpp import backtest_ref, prices_cache, sweep_grid, sweep_numpy, sweep_ref
from analytics_cpp.sweep_grid import METRIC_FLOATS, METRIC_INTS, METRICS
from analytics_cpp.tests.test_backtest_ref import CLOSE, OPEN
from analytics_cpp.tests.test_cpp_parity import BUILD_CMD

try:
    from analytics_cpp import _backtest_cpp
    IMPORT_ERROR = None
except ImportError as exc:
    _backtest_cpp = None
    IMPORT_ERROR = exc


def cpp():
    """The C++ module; FAIL (never skip) when it is not built."""
    if _backtest_cpp is None:
        pytest.fail(f"C++ module not built ({IMPORT_ERROR}). Build first: {BUILD_CMD}")
    return _backtest_cpp


def cpp_sweep(*args, **kwargs):
    return cpp().sweep(*args, **kwargs)


SWEEPS = [sweep_ref.sweep, sweep_numpy.sweep, cpp_sweep]
SWEEP_IDS = ["ref", "numpy", "cpp"]


def float_bits(x):
    return np.asarray(x, dtype=np.float64).view(np.uint64)


def assert_same_bits(label, a, b):
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    assert a.shape == b.shape, label
    differ = np.flatnonzero(float_bits(a) != float_bits(b))
    if len(differ):
        i = differ[0]
        pytest.fail(f"{label}: {len(differ)} values differ, first at [{i}]: {a.flat[i]!r} vs {b.flat[i]!r}")


def assert_same_sweep(label, got, want):
    """Two sweep outputs: the same keys, dtypes, shapes and bits."""
    assert list(got) == list(want) == list(METRICS), label
    for key in METRIC_FLOATS:
        assert got[key].dtype == want[key].dtype == np.float64, f"{label} {key}"
        assert_same_bits(f"{label} {key}", got[key], want[key])
    for key in METRIC_INTS:
        assert got[key].dtype == want[key].dtype == np.int64, f"{label} {key}"
        assert got[key].shape == want[key].shape, f"{label} {key}"
        assert np.array_equal(got[key], want[key]), f"{label} {key}"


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


ALL_WINDOWS = range(5, 301)


@pytest.fixture(scope="module")
def c1_smas(stocks):
    """backtest_ref.sma for every window 5..300 and every stock, computed once (about 27 s)."""
    _, _, close = stocks
    return {(j, w): np.array(backtest_ref.sma(close[:, j].tolist(), w))
            for j in range(close.shape[1]) for w in ALL_WINDOWS}


@pytest.fixture(scope="module")
def ref_bench(stocks):
    """sweep_ref on the benchmark grid (about 8 s), shared by the parity tests."""
    _, open_, close = stocks
    pair_short, pair_long = sweep_grid.bench_pairs()
    return sweep_ref.sweep(open_, close, pair_short, pair_long, sweep_grid.START, sweep_grid.COST_BPS)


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


def test_sma_shared_all_windows_real_cache(stocks, c1_smas):
    """Every window 5..300, every stock: bitwise equal to backtest_ref.sma."""
    _, _, close = stocks
    for j in range(close.shape[1]):
        smas = sweep_ref.sma_shared(close[:, j].tolist(), ALL_WINDOWS)
        assert sorted(smas) == list(ALL_WINDOWS)
        for w in ALL_WINDOWS:
            assert_same_bits(f"stock {j} w={w}", smas[w], c1_smas[j, w])


def test_numpy_sma_all_windows_real_cache(stocks, c1_smas):
    """NumPy SMA on the signal days start-1..T-2: bitwise equal to backtest_ref.sma there."""
    _, _, close = stocks
    T, t0 = close.shape[0], sweep_grid.START
    smas = sweep_numpy.sma_window_days(np.ascontiguousarray(close.T), ALL_WINDOWS, t0)
    assert sorted(smas) == list(ALL_WINDOWS)
    for w in ALL_WINDOWS:
        assert smas[w].shape == (close.shape[1], T - t0)
        for j in range(close.shape[1]):
            assert_same_bits(f"stock {j} w={w}", smas[w][j], c1_smas[j, w][t0 - 1:T - 1])


@pytest.mark.parametrize("w", [1, 2, 3, 9])
def test_numpy_sma_hand_series_start_equals_window(w):
    # t0 = w: the first signal day t0-1 = w-1 is the first defined SMA day
    close_t = np.array([CLOSE], dtype=np.float64)
    smas = sweep_numpy.sma_window_days(close_t, [w], w)
    assert_same_bits(f"w={w}", smas[w][0], backtest_ref.sma([float(x) for x in CLOSE], w)[w - 1:-1])


# --- sweep_ref == backtest_ref.backtest, pair by pair -------------------------

def random_stocks(seed, T, N):
    """N random walks rounded to cents, open within +-2 % of the close: [T, N]."""
    rng = np.random.default_rng(seed)
    close = np.round(100.0 * np.cumprod(1.0 + rng.uniform(-0.03, 0.03, (T, N)), axis=0), 2)
    open_ = np.round(close * (1.0 + rng.uniform(-0.02, 0.02, (T, N))), 2)
    return open_, close


RANDOM_CASES = [(20, 0.0), (20, 10.0), (35, 2.5), (59, 50.0)]


@pytest.mark.parametrize("start, cost_bps", RANDOM_CASES)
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


# --- sweep_numpy == sweep_ref -------------------------------------------------

def test_numpy_bench_grid_real_cache(stocks, ref_bench):
    _, open_, close = stocks
    pair_short, pair_long = sweep_grid.bench_pairs()
    out = sweep_numpy.sweep(open_, close, pair_short, pair_long, sweep_grid.START, sweep_grid.COST_BPS)
    assert_same_sweep("bench grid", out, ref_bench)


@pytest.mark.parametrize("start, cost_bps", RANDOM_CASES)
def test_numpy_random_stocks(start, cost_bps):
    open_, close = random_stocks(7, 60, 3)
    pair_short, pair_long = sweep_grid.pairs([1, 2, 5, 10], [3, 10, 20])
    assert_same_sweep(f"start={start} cost={cost_bps}",
                      sweep_numpy.sweep(open_, close, pair_short, pair_long, start, cost_bps),
                      sweep_ref.sweep(open_, close, pair_short, pair_long, start, cost_bps))


def test_numpy_one_window_day():
    # T = 11, long = 10, start = 10: N = 1, the Sharpe "N < 2" branch
    open_, close = random_stocks(9, 11, 2)
    args = (open_, close, [1, 2, 5], [10, 10, 10], 10, 5.0)
    assert_same_sweep("N = 1", sweep_numpy.sweep(*args), sweep_ref.sweep(*args))


def test_numpy_infinite_price_nan_path():
    # +inf passes the "> 0" check; equity becomes inf, then inf * 0 = NaN.
    # C1's "if e > peak" / "if dd > max_dd" ignore NaN; NumPy must too (fmax).
    open_, close = HAND_OPEN.copy(), HAND_CLOSE.copy()
    close[8, 0] = math.inf
    args = (open_, close, [1, 2], [2, 3], 3)
    out = sweep_numpy.sweep(*args)
    assert_same_sweep("inf price", out, sweep_ref.sweep(*args))
    assert np.isnan(out["total_return"]).any()           # the NaN path really ran


def test_numpy_pow_cases():
    # exponent 36 (an integer), equity < 0: a valid number, the same bits
    args = (HAND_OPEN, HAND_CLOSE, [2], [3], 3, 20000)
    assert_same_sweep("pow", sweep_numpy.sweep(*args), sweep_ref.sweep(*args))
    # exponent 50.4, equity < 0: ValueError (math domain error)
    with pytest.raises(ValueError, match="math domain error"):
        sweep_numpy.sweep(HAND_OPEN, HAND_CLOSE, [2], [3], 5, 20000)


# --- C++ sweep == sweep_ref (and C1) -----------------------------------------

def max_threads():
    return cpp().hardware_threads()


def test_hardware_threads():
    assert max_threads() >= 1


def test_cpp_sma_all_windows_real_cache(stocks, c1_smas):
    """The SMAs the C++ sweep uses (days start-1..T-2): bitwise equal to backtest_ref.sma."""
    _, _, close = stocks
    T, t0 = close.shape[0], sweep_grid.START
    windows = list(ALL_WINDOWS)
    for j in range(close.shape[1]):
        smas = cpp().sma_signal_days(close[:, j], windows, t0)
        assert smas.dtype == np.float64 and smas.shape == (len(windows), T - t0)
        for i, w in enumerate(windows):
            assert_same_bits(f"stock {j} w={w}", smas[i], c1_smas[j, w][t0 - 1:T - 1])


@pytest.mark.parametrize("w", [1, 2, 3, 9])
def test_cpp_sma_hand_series_start_equals_window(w):
    smas = cpp().sma_signal_days(CLOSE, [w], w)
    assert_same_bits(f"w={w}", smas[0], backtest_ref.sma([float(x) for x in CLOSE], w)[w - 1:-1])


def test_cpp_sma_window_order_is_kept():
    smas = cpp().sma_signal_days(CLOSE, [3, 1, 2], 3)
    for i, w in enumerate([3, 1, 2]):
        assert_same_bits(f"w={w}", smas[i], backtest_ref.sma([float(x) for x in CLOSE], w)[2:-1])


@pytest.mark.parametrize("windows, start, message", [
    ([0], 3, "1 .. start"),
    ([4], 3, "1 .. start"),
    ([2, 2], 3, "unique"),
    ([2], 10, "start must be <= T - 1"),
])
def test_cpp_sma_invalid(windows, start, message):
    with pytest.raises(ValueError, match=message):
        cpp().sma_signal_days(CLOSE, windows, start)


def thread_counts():
    return [1, 2, max_threads()]


def test_cpp_bench_grid_real_cache_all_thread_counts(stocks, ref_bench):
    _, open_, close = stocks
    pair_short, pair_long = sweep_grid.bench_pairs()
    for n in thread_counts():
        out = cpp().sweep(open_, close, pair_short, pair_long, sweep_grid.START, sweep_grid.COST_BPS, n)
        assert_same_sweep(f"bench grid, {n} threads", out, ref_bench)


@pytest.fixture(scope="module")
def cpp_full(stocks):
    """The C++ sweep on the full grid with all threads (about 0.3 s)."""
    _, open_, close = stocks
    pair_short, pair_long = sweep_grid.full_pairs()
    return cpp().sweep(open_, close, pair_short, pair_long, sweep_grid.START, sweep_grid.COST_BPS, 0)


def test_cpp_full_grid_thread_counts_identical(stocks, cpp_full):
    _, open_, close = stocks
    pair_short, pair_long = sweep_grid.full_pairs()
    for n in (1, 2, 3, 7):
        out = cpp().sweep(open_, close, pair_short, pair_long, sweep_grid.START, sweep_grid.COST_BPS, n)
        assert_same_sweep(f"full grid, {n} vs {max_threads()} threads", out, cpp_full)


def test_cpp_full_grid_spot_check_vs_backtest(stocks, cpp_full):
    """200 random (stock, pair) items of the full grid == backtest_ref.backtest (C1)."""
    _, open_, close = stocks
    pair_short, pair_long = sweep_grid.full_pairs()
    rng = np.random.default_rng(5200)
    items = rng.choice(close.shape[1] * len(pair_short), size=200, replace=False)
    for item in items.tolist():
        j, p = divmod(item, len(pair_short))
        s, l = int(pair_short[p]), int(pair_long[p])
        m = backtest_ref.backtest(open_[:, j], close[:, j], s, l, sweep_grid.COST_BPS, sweep_grid.START).metrics
        for key in METRIC_FLOATS:
            assert float_bits(cpp_full[key][j, p]) == float_bits(m[key]), \
                f"stock {j} short={s} long={l} {key}: C++ {cpp_full[key][j, p]!r} vs C1 {m[key]!r}"
        for key in METRIC_INTS:
            assert cpp_full[key][j, p] == m[key], f"stock {j} short={s} long={l} {key}"


@pytest.mark.parametrize("n_threads", [1, 3, 1000])
@pytest.mark.parametrize("start, cost_bps", RANDOM_CASES)
def test_cpp_random_stocks(start, cost_bps, n_threads):
    # 1000 threads > 36 items: the thread count is cut to the number of items
    open_, close = random_stocks(7, 60, 3)
    pair_short, pair_long = sweep_grid.pairs([1, 2, 5, 10], [3, 10, 20])
    assert_same_sweep(f"start={start} cost={cost_bps} threads={n_threads}",
                      cpp().sweep(open_, close, pair_short, pair_long, start, cost_bps, n_threads),
                      sweep_ref.sweep(open_, close, pair_short, pair_long, start, cost_bps))


def test_cpp_strided_input_is_converted():
    # a non-contiguous [T, N] view is copied by pybind11 first; the result is the same
    open_, close = random_stocks(10, 60, 6)
    args = ([1, 2, 5], [3, 10, 20], 25, 5.0)
    assert not close[:, ::2].flags["C_CONTIGUOUS"]
    assert_same_sweep("strided", cpp().sweep(open_[:, ::2], close[:, ::2], *args),
                      sweep_ref.sweep(open_[:, ::2], close[:, ::2], *args))


def test_cpp_one_window_day():
    open_, close = random_stocks(9, 11, 2)
    args = (open_, close, [1, 2, 5], [10, 10, 10], 10, 5.0)
    assert_same_sweep("N = 1", cpp().sweep(*args), sweep_ref.sweep(*args))


def test_cpp_infinite_price_nan_path():
    open_, close = HAND_OPEN.copy(), HAND_CLOSE.copy()
    close[8, 0] = math.inf
    args = (open_, close, [1, 2], [2, 3], 3)
    out = cpp().sweep(*args)
    assert_same_sweep("inf price", out, sweep_ref.sweep(*args))
    assert np.isnan(out["total_return"]).any()


def test_cpp_pow_cases():
    args = (HAND_OPEN, HAND_CLOSE, [2], [3], 3, 20000)
    assert_same_sweep("pow", cpp().sweep(*args), sweep_ref.sweep(*args))
    for n in thread_counts():
        with pytest.raises(ValueError, match="math domain error"):
            cpp().sweep(HAND_OPEN, HAND_CLOSE, [2], [3], 5, 20000, n)


def test_cpp_pow_overflow():
    # entry at open 1, close 100: equity 100, N = 1 -> 100 ** 252 overflows
    args = (np.array([[10.0], [10.0], [1.0]]), np.array([[10.0], [20.0], [100.0]]), [1], [2], 2)
    with pytest.raises(OverflowError, match="math range error"):
        sweep_ref.sweep(*args)
    with pytest.raises(OverflowError, match="math range error"):
        cpp().sweep(*args)


# Two stocks, cost 20000 bps (c = 2), pair (1, 2), start 3 (N = 5, exponent 50.4):
# A: entry at open 1, close 1e7 and rising -> equity ~1e7 -> e ** 50.4 overflows
# B: entry at open 3, close 3.03 -> r = -1.99, equity < 0 -> math domain error
STOCK_A = ([1, 2, 3, 1, 1, 1, 1, 1], [1, 2, 3, 1e7, 1.01e7, 1.02e7, 1.03e7, 1.04e7])
STOCK_B = ([1, 2, 3, 3, 3, 3, 3, 3], [1, 2, 3, 3.03, 3.06, 3.09, 3.12, 3.15])


@pytest.mark.parametrize("first, second, error", [
    (STOCK_A, STOCK_B, OverflowError),
    (STOCK_B, STOCK_A, ValueError),
])
def test_cpp_first_error_wins_for_any_thread_count(first, second, error):
    """Several items fail: every thread count raises the error of the FIRST failing
    item (stock-major order), the same one sweep_ref raises."""
    open_ = np.array([first[0], second[0]], dtype=np.float64).T
    close = np.array([first[1], second[1]], dtype=np.float64).T
    args = (open_, close, [1], [2], 3, 20000)
    with pytest.raises(error):
        sweep_ref.sweep(*args)
    for n in (1, 2, 16):
        with pytest.raises(error):
            cpp().sweep(*args, n)


@pytest.mark.parametrize("n_threads", [-1])
def test_cpp_negative_threads(n_threads):
    with pytest.raises(ValueError, match="n_threads must be >= 0"):
        cpp().sweep(HAND_OPEN, HAND_CLOSE, [2], [3], 3, 0.0, n_threads)


def test_cpp_none_and_zero_threads_mean_all():
    open_, close = random_stocks(11, 60, 3)
    args = (open_, close, [1, 2, 5], [3, 10, 20], 25, 5.0)
    want = sweep_ref.sweep(*args)
    assert_same_sweep("None", cpp().sweep(*args, None), want)
    assert_same_sweep("0", cpp().sweep(*args, 0), want)


@pytest.mark.parametrize("sweep", SWEEPS, ids=SWEEP_IDS)
def test_inputs_unchanged(sweep):
    open_, close = random_stocks(8, 40, 2)
    before = (open_.copy(), close.copy())
    sweep(open_, close, *sweep_grid.pairs([2, 3], [5, 10]), 12, 5.0)
    assert_same_bits("open", open_, before[0])
    assert_same_bits("close", close, before[1])


# --- invalid input: the same exception (and message) as backtest_ref ---------

HAND_OPEN = np.array([OPEN], dtype=np.float64).T     # [10, 1]
HAND_CLOSE = np.array([CLOSE], dtype=np.float64).T


@pytest.mark.parametrize("sweep", SWEEPS, ids=SWEEP_IDS)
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
def test_invalid_arguments_like_backtest(sweep, short, long, start, cost_bps):
    with pytest.raises(ValueError) as expected:
        backtest_ref.backtest(OPEN, CLOSE, short, long, cost_bps, start)
    with pytest.raises(ValueError, match="^" + re.escape(str(expected.value)) + "$"):
        sweep(HAND_OPEN, HAND_CLOSE, [short], [long], start, cost_bps)


@pytest.mark.parametrize("sweep", SWEEPS, ids=SWEEP_IDS)
def test_one_bad_pair_rejects_the_whole_grid(sweep):
    with pytest.raises(ValueError, match="short must be < long"):
        sweep(HAND_OPEN, HAND_CLOSE, [2, 4], [3, 3], 3)


@pytest.mark.parametrize("sweep", SWEEPS, ids=SWEEP_IDS)
@pytest.mark.parametrize("bad, value", [("close", math.nan), ("open", 0.0), ("open", -1.0)])
def test_invalid_prices(sweep, bad, value):
    open_, close = HAND_OPEN.copy(), HAND_CLOSE.copy()
    (close if bad == "close" else open_)[9, 0] = value
    with pytest.raises(ValueError, match=f"{bad} must be positive numbers without NaN"):
        sweep(open_, close, [2], [3], 3)


@pytest.mark.parametrize("sweep", SWEEPS, ids=SWEEP_IDS)
def test_bad_open_is_reported_before_bad_close(sweep):
    open_, close = HAND_OPEN.copy(), HAND_CLOSE.copy()
    open_[9, 0], close[0, 0] = 0.0, math.nan
    with pytest.raises(ValueError, match="open must be positive"):
        sweep(open_, close, [2], [3], 3)


@pytest.mark.parametrize("sweep", SWEEPS, ids=SWEEP_IDS)
@pytest.mark.parametrize("open_, close, pair_short, pair_long, message", [
    (OPEN, CLOSE, [2], [3], "must be 2-D"),
    (HAND_OPEN[:-1], HAND_CLOSE, [2], [3], "same shape"),
    (HAND_OPEN, HAND_CLOSE, [2, 2], [3], "same length"),
    (HAND_OPEN, HAND_CLOSE, [], [], "at least one pair"),
    (np.empty((10, 0)), np.empty((10, 0)), [2], [3], "at least one stock"),
])
def test_invalid_shapes(sweep, open_, close, pair_short, pair_long, message):
    with pytest.raises(ValueError, match=message):
        sweep(open_, close, pair_short, pair_long, 3)


@pytest.mark.parametrize("sweep", SWEEPS, ids=SWEEP_IDS)
def test_float_window_is_type_error(sweep):
    with pytest.raises(TypeError):
        sweep(HAND_OPEN, HAND_CLOSE, [2.5], [3], 3)


def test_pow_errors_like_backtest():
    # start = 5: N = 5 -> exponent 50.4; equity < 0 with c = 2 (same case as the C2 tests)
    with pytest.raises(ValueError):
        backtest_ref.backtest(OPEN, CLOSE, 2, 3, cost_bps=20000, start=5)
    with pytest.raises(ValueError, match="math domain error"):
        sweep_ref.sweep(HAND_OPEN, HAND_CLOSE, [2], [3], 5, 20000)
    # N = 7 -> exponent 36 (an integer): a valid number, the same bits
    out = sweep_ref.sweep(HAND_OPEN, HAND_CLOSE, [2], [3], 3, 20000)
    assert_matches_backtest(out, HAND_OPEN, HAND_CLOSE, [2], [3], 3, 20000, label="pow")
