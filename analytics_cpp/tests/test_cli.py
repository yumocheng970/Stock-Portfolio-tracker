"""CLI tests on a small synthetic cache (no DB, no real prices.npz needed)."""
import numpy as np
import pytest

from analytics_cpp import prices_cache
from analytics_cpp.backtest_cli import main


@pytest.fixture
def cache_path(tmp_path):
    # Same 10-day hand series as test_backtest_ref.py, for ticker AAA; ^GSPC rising.
    open_ = [10, 10.5, 11.5, 12.5, 10.5, 10.5, 11, 12.5, 12.5, 11.5]
    close = [10, 11, 12, 11, 10, 11, 12, 13, 12, 11]
    gspc = [100.0 + t for t in range(10)]
    dates = np.arange("2024-01-01", "2024-01-11", dtype="datetime64[D]")
    path = tmp_path / "prices.npz"
    prices_cache.save(path, dates, ["AAA", "^GSPC"],
                      np.column_stack([open_, gspc]), np.column_stack([close, gspc]),
                      [False, True], {})
    return str(path)


def test_report(cache_path, capsys):
    assert main(["aaa", "--short", "2", "--long", "3", "--cache", cache_path]) == 0
    out = capsys.readouterr().out
    assert "AAA  SMA 2/3  cost 0 bps" in out
    assert "Window: 2024-01-04 .. 2024-01-10  (7 days, start index 3)" in out
    assert "-26.08 %" in out          # strategy total return
    assert "-12.00 %" in out          # buy-and-hold total return
    assert "excludes dividends" in out


def test_start_option(cache_path, capsys):
    assert main(["AAA", "--short", "2", "--long", "3", "--start", "6", "--cache", cache_path]) == 0
    assert "(4 days, start index 6)" in capsys.readouterr().out


def test_benchmark_tag(cache_path, capsys):
    assert main(["^GSPC", "--short", "2", "--long", "3", "--cache", cache_path]) == 0
    assert "^GSPC (benchmark)" in capsys.readouterr().out


def test_unknown_ticker(cache_path, capsys):
    assert main(["ZZZ", "--short", "2", "--long", "3", "--cache", cache_path]) == 2
    assert "Available: AAA, ^GSPC" in capsys.readouterr().out


def test_invalid_windows(cache_path, capsys):
    assert main(["AAA", "--short", "3", "--long", "3", "--cache", cache_path]) == 2
    assert "Error: short must be < long" in capsys.readouterr().out


def test_missing_cache(tmp_path, capsys):
    assert main(["AAA", "--short", "2", "--long", "3", "--cache", str(tmp_path / "none.npz")]) == 1
    assert "build_cache" in capsys.readouterr().out
