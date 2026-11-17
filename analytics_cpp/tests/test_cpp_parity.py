"""C2 parity: the C++ backtester must reproduce C1 (backtest_ref) bit for bit.

Bitwise equal (same 64 bits, so NaN positions and the sign of zero count too):
sma_short, sma_long, daily_ret, equity, total_return, sharpe, max_drawdown.
Exactly equal: signal, position (values and int64 dtype), t0, trades, n_days.
annualized: within 1e-12 relative, because math.pow / std::pow are not
guaranteed to round the same way.

Build first (repo root, conda env spt-cpp):
    cmake -S analytics_cpp -B analytics_cpp/build -G Ninja -DCMAKE_BUILD_TYPE=Release
    cmake --build analytics_cpp/build
"""
import itertools
import math
import struct

import numpy as np
import pytest

from analytics_cpp import backtest_ref, prices_cache
from analytics_cpp.tests.test_backtest_ref import CLOSE, OPEN

BUILD_CMD = ("cmake -S analytics_cpp -B analytics_cpp/build -G Ninja -DCMAKE_BUILD_TYPE=Release"
             " && cmake --build analytics_cpp/build")

try:
    from analytics_cpp import _backtest_cpp
    IMPORT_ERROR = None
except ImportError as exc:
    _backtest_cpp = None
    IMPORT_ERROR = exc


@pytest.fixture(autouse=True)
def require_module():
    """FAIL (never skip) every test when the module is not built."""
    if _backtest_cpp is None:
        pytest.fail(f"C++ module not built ({IMPORT_ERROR}). Build first: {BUILD_CMD}")


ANNUALIZED_REL = 1e-12
ARRAYS = ("sma_short", "sma_long", "daily_ret", "equity")
EXACT_METRICS = ("total_return", "sharpe", "max_drawdown")


def bits(x):
    """The 8 bytes of a float: equal bits, not just ==."""
    return struct.pack("<d", x)


def assert_bits(name, cpp, py):
    """Same dtype, shape and 64-bit patterns (stricter than np.array_equal: -0.0 != 0.0)."""
    assert cpp.dtype == py.dtype == np.float64, name
    assert cpp.shape == py.shape, name
    differ = np.flatnonzero(cpp.view(np.uint64) != py.view(np.uint64))
    if len(differ):
        i = differ[0]
        pytest.fail(f"{name}: {len(differ)} values differ, first at [{i}]: "
                    f"C++ {cpp[i]!r} vs Python {py[i]!r}")


def assert_metrics(label, cpp, py):
    assert cpp.keys() == py.keys(), label
    for key in EXACT_METRICS:
        assert bits(cpp[key]) == bits(py[key]), f"{label}.{key}: C++ {cpp[key]!r} vs Python {py[key]!r}"
    for key in ("trades", "n_days"):
        assert type(cpp[key]) is int and cpp[key] == py[key], f"{label}.{key}"
    assert cpp["annualized"] == pytest.approx(
        py["annualized"], rel=ANNUALIZED_REL, abs=0, nan_ok=True), f"{label}.annualized"


def compare(open_, close, short, long, cost_bps=0.0, start=None, label=""):
    """Run both versions on the same inputs and require identical results."""
    py = backtest_ref.backtest(open_, close, short, long, cost_bps, start)
    cpp = _backtest_cpp.backtest(open_, close, short, long, cost_bps, start)
    where = f"{label} short={short} long={long} cost_bps={cost_bps} start={start}"

    for name in ARRAYS:
        assert_bits(f"{where}: {name}", cpp[name], getattr(py, name))
    for name in ("signal", "position"):
        assert cpp[name].dtype == getattr(py, name).dtype, f"{where}: {name} dtype"
        assert np.array_equal(cpp[name], getattr(py, name)), f"{where}: {name}"
    assert cpp["t0"] == py.t0, where
    assert_metrics(f"{where}: metrics", cpp["metrics"], py.metrics)
    assert_metrics(f"{where}: bh_metrics", cpp["bh_metrics"], py.bh_metrics)


# --- hand series (the C1 test data, passed as Python lists) -------------------

@pytest.mark.parametrize("kwargs", [
    dict(),                    # the worked example
    dict(cost_bps=10),         # cost on entry and exit days
    dict(start=4),             # window starts while long: entry at open[4]
    dict(start=6),             # earlier trades dropped
])
def test_hand_series(kwargs):
    compare(OPEN, CLOSE, 2, 3, **kwargs)


# --- random walks (contiguous float64 arrays: the no-copy path) ---------------

def random_prices(seed, T):
    """Random walk rounded to cents, open within +-2 % of the close."""
    rng = np.random.default_rng(seed)
    close = np.round(100.0 * np.cumprod(1.0 + rng.uniform(-0.03, 0.03, T)), 2)
    open_ = np.round(close * (1.0 + rng.uniform(-0.02, 0.02, T)), 2)
    return open_, close


def random_cases():
    """(seed, T, short, long, start, cost_bps). T = 11 with long = 10 gives N = 1."""
    cases = []
    for seed, T in [(1, 11), (2, 12), (3, 60), (4, 300)]:
        for short, long in itertools.combinations([1, 2, 3, 5, 10, 20, 50], 2):
            if T < long + 1:
                continue
            for start in sorted({long, min(long + 7, T - 1), T - 1}):
                for cost_bps in (0.0, 2.5, 10.0, 50.0):
                    cases.append((seed, T, short, long, start, cost_bps))
    return cases


def test_inputs_unchanged():
    # contiguous float64 arrays reach C++ without a copy, so C++ must only read them
    open_, close = random_prices(5, 120)
    open_before, close_before = open_.copy(), close.copy()
    _backtest_cpp.backtest(open_, close, 5, 20, cost_bps=10.0)
    assert_bits("open", open_, open_before)
    assert_bits("close", close, close_before)


@pytest.mark.parametrize("seed, T, short, long, start, cost_bps", random_cases())
def test_random_series(seed, T, short, long, start, cost_bps):
    open_, close = random_prices(seed, T)
    compare(open_, close, short, long, cost_bps, start, label=f"seed={seed} T={T}")


# --- real cache (strided columns close[:, j]: the converted-copy path) --------

@pytest.fixture(scope="module")
def cache():
    if not prices_cache.DEFAULT_PATH.exists():
        pytest.skip("run build_cache first (python -m analytics_cpp.build_cache)")
    return prices_cache.load()


@pytest.mark.parametrize("short, long, start, cost_bps", [
    (5, 20, None, 0.0),
    (20, 50, None, 0.0),
    (50, 200, None, 0.0),
    (20, 50, 300, 0.0),
    (50, 200, 300, 5.0),
])
def test_real_cache(cache, short, long, start, cost_bps):
    stocks = np.flatnonzero(~cache["is_benchmark"])
    assert len(stocks) == 25
    for j in stocks:
        compare(cache["open"][:, j], cache["close"][:, j], short, long, cost_bps, start,
                label=str(cache["tickers"][j]))


# --- invalid input: the same exception in both --------------------------------

def both_raise(exc_type, *args, **kwargs):
    for fn in (backtest_ref.backtest, _backtest_cpp.backtest):
        with pytest.raises(exc_type):
            fn(*args, **kwargs)


@pytest.mark.parametrize("kwargs", [
    dict(short=3, long=3),                    # short == long
    dict(short=5, long=3),                    # short > long
    dict(short=0, long=3),                    # short < 1
    dict(short=2, long=3, start=2),           # start < long
    dict(short=2, long=3, start=10),          # start > T - 1
    dict(short=2, long=3, cost_bps=-1),
    dict(short=2, long=3, cost_bps=math.nan),
    dict(short=2, long=10),                   # T = 10 < long + 1
])
def test_invalid_arguments(kwargs):
    both_raise(ValueError, OPEN, CLOSE, **kwargs)


@pytest.mark.parametrize("open_, close", [
    (OPEN, CLOSE[:-1] + [math.nan]),
    (OPEN[:-1] + [0.0], CLOSE),
    (OPEN[:-1] + [-1.0], CLOSE),
    (OPEN[:-1], CLOSE),                       # different lengths
    ([OPEN, OPEN], CLOSE),                    # 2-D
])
def test_invalid_prices(open_, close):
    both_raise(ValueError, open_, close, 2, 3)


def test_float_window_is_type_error():
    both_raise(TypeError, OPEN, CLOSE, 2.5, 3)


# --- math.pow mirroring (annualized) ------------------------------------------

def test_pow_negative_base_integer_exponent():
    # cost 20000 bps (c = 2) drives equity below 0; N = 7 -> exponent 36 (an integer): valid
    compare(OPEN, CLOSE, 2, 3, cost_bps=20000)


def test_pow_negative_base_fraction_is_value_error():
    # start = 5: N = 5 -> exponent 50.4; entry on day 7 with c = 2 makes equity < 0
    both_raise(ValueError, OPEN, CLOSE, 2, 3, cost_bps=20000, start=5)


def test_pow_overflow_is_overflow_error():
    # strategy stays flat (SMA1 == SMA2 on day 1); buy-and-hold enters at open 1, closes 100:
    # equity 100, N = 1 -> 100 ** 252 overflows
    both_raise(OverflowError, [10.0, 10.0, 1.0], [10.0, 10.0, 100.0], 1, 2)


def test_infinite_price_passes_check_and_matches():
    # +inf passes "> 0" in both; equity becomes inf, then inf * 0 = NaN
    close = list(CLOSE)
    close[8] = math.inf
    compare(OPEN, close, 2, 3)
