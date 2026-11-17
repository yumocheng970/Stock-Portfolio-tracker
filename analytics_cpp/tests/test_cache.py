"""Price cache tests: round trip (synthetic, no DB) and split sanity (real cache)."""
import numpy as np
import pytest

from analytics_cpp import prices_cache
from analytics_cpp.build_cache import read_env_file, rows_to_arrays

SPLIT_TICKERS = ["NVDA", "AMZN", "GOOGL", "TSLA"]  # NVDA 2024, AMZN/GOOGL/TSLA 2022


def test_round_trip(tmp_path):
    dates = np.array(["2024-01-02", "2024-01-03", "2024-01-05"], dtype="datetime64[D]")
    tickers = np.array(["AAA", "^GSPC"])
    open_ = np.array([[10.0, 4700.5], [10.5, np.nan], [11.25, 4710.0]])
    close = np.array([[10.25, 4705.0], [10.75, np.nan], [11.0, 4720.25]])
    is_benchmark = np.array([False, True])
    meta = {"first_date": "2024-01-02", "row_count": 5}

    path = tmp_path / "sub" / "prices.npz"
    prices_cache.save(path, dates, tickers, open_, close, is_benchmark, meta)
    cache = prices_cache.load(path)

    assert cache["dates"].dtype == np.dtype("datetime64[D]")
    assert cache["open"].dtype == cache["close"].dtype == np.float64
    assert cache["is_benchmark"].dtype == bool
    assert cache["open"].shape == cache["close"].shape == (3, 2)
    np.testing.assert_array_equal(cache["dates"], dates)
    np.testing.assert_array_equal(cache["tickers"], tickers)
    np.testing.assert_array_equal(cache["open"], open_)  # NaN == NaN here
    np.testing.assert_array_equal(cache["close"], close)
    np.testing.assert_array_equal(cache["is_benchmark"], is_benchmark)
    assert cache["meta"] == meta


def test_save_rejects_wrong_shape(tmp_path):
    with pytest.raises(ValueError):
        prices_cache.save(tmp_path / "p.npz", ["2024-01-02"], ["A", "B"],
                          np.ones((1, 1)), np.ones((1, 2)), [False, False], {})


def test_rows_to_arrays_fills_gaps_with_nan():
    import datetime as dt
    d1, d2 = dt.date(2024, 1, 2), dt.date(2024, 1, 3)
    rows = [("BBB", d1, 1.0, 2.0, "STOCK"), ("BBB", d2, 3.0, 4.0, "STOCK"),
            ("^GSPC", d2, 5.0, 6.0, "INDEX")]
    dates, tickers, open_, close, is_benchmark = rows_to_arrays(rows)
    assert list(tickers) == ["BBB", "^GSPC"]
    assert list(dates) == [np.datetime64("2024-01-02"), np.datetime64("2024-01-03")]
    assert np.isnan(open_[0, 1]) and np.isnan(close[0, 1])
    assert close[1, 1] == 6.0
    assert list(is_benchmark) == [False, True]


def test_read_env_file_quotes(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# comment\nDB_NAME='my db'\nDB_PASSWORD='it\\'s'\n"
                   'DB_HOST="/tmp"\nDB_USER=\n', encoding="utf-8")
    assert read_env_file(env) == {"DB_NAME": "my db", "DB_PASSWORD": "it's",
                                  "DB_HOST": "/tmp", "DB_USER": ""}


@pytest.fixture
def real_cache():
    if not prices_cache.DEFAULT_PATH.exists():
        pytest.skip("run build_cache first (python -m analytics_cpp.build_cache)")
    return prices_cache.load()


def test_real_cache_shapes(real_cache):
    T, N = len(real_cache["dates"]), len(real_cache["tickers"])
    assert real_cache["open"].shape == real_cache["close"].shape == (T, N)
    assert np.all(np.diff(real_cache["dates"]) > np.timedelta64(0, "D"))
    assert list(real_cache["tickers"][real_cache["is_benchmark"]]) == ["^GSPC"]


def test_no_split_jumps(real_cache):
    """Split-adjusted prices: no daily move beyond +-50% (a 10:1 split would be -90%)."""
    tickers = list(real_cache["tickers"])
    for name in SPLIT_TICKERS:
        assert name in tickers
    for j, name in enumerate(tickers):
        o, c = real_cache["open"][:, j], real_cache["close"][:, j]
        ok = ~np.isnan(c[1:]) & ~np.isnan(c[:-1]) & ~np.isnan(o[1:])
        close_move = np.abs(c[1:][ok] / c[:-1][ok] - 1.0)
        open_move = np.abs(o[1:][ok] / c[:-1][ok] - 1.0)
        assert close_move.max() < 0.5, name
        assert open_move.max() < 0.5, name
