"""Run the C1 reference backtest for one ticker and compare with buy-and-hold.

From the repo root, in the conda env spt-cpp:
    python -m analytics_cpp.backtest_cli NVDA --short 20 --long 50
    python -m analytics_cpp.backtest_cli NVDA --short 50 --long 200 --start 300 --cost-bps 5

Reads analytics_cpp/data/prices.npz (python -m analytics_cpp.build_cache).
Exit codes: 0 ok, 1 no cache, 2 bad input (unknown ticker, invalid windows).
"""
import argparse
import sys

from analytics_cpp import prices_cache
from analytics_cpp.backtest_ref import backtest


def pct(x):
    """0.1234 -> '+12.34 %' (thousands separators for big numbers)."""
    return f"{x * 100:+,.2f} %"


def report(ticker, is_benchmark, dates, res, short, long, cost_bps):
    """The text the CLI prints, as one string (easy to test)."""
    m, bh = res.metrics, res.bh_metrics
    tag = " (benchmark)" if is_benchmark else ""
    rows = [
        ("Total return", pct(m["total_return"]), pct(bh["total_return"])),
        ("Annualized", pct(m["annualized"]), pct(bh["annualized"])),
        ("Sharpe", f"{m['sharpe']:.3f}", f"{bh['sharpe']:.3f}"),
        ("Max drawdown", pct(-m["max_drawdown"]), pct(-bh["max_drawdown"])),
        ("Trades", str(m["trades"]), str(bh["trades"])),
    ]
    lines = [
        f"{ticker}{tag}  SMA {short}/{long}  cost {cost_bps:g} bps",
        f"Window: {dates[res.t0]} .. {dates[-1]}  ({m['n_days']} days, start index {res.t0})",
        "Prices: split-adjusted, price return only (excludes dividends)",
        "",
        f"{'':<14}{'Strategy':>14}{'Buy & hold':>14}",
    ]
    lines += [f"{label:<14}{a:>14}{b:>14}" for label, a, b in rows]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="SMA crossover backtest vs buy-and-hold (C1 reference).")
    parser.add_argument("ticker")
    parser.add_argument("--short", type=int, required=True, help="short SMA window (days)")
    parser.add_argument("--long", type=int, required=True, help="long SMA window (days)")
    parser.add_argument("--start", type=int, default=None,
                        help="first window day as an index into the dates (default = long)")
    parser.add_argument("--cost-bps", type=float, default=0.0, help="cost per entry/exit in bps")
    parser.add_argument("--cache", default=str(prices_cache.DEFAULT_PATH))
    args = parser.parse_args(argv)

    try:
        cache = prices_cache.load(args.cache)
    except FileNotFoundError:
        print(f"No price cache at {args.cache}. Run: python -m analytics_cpp.build_cache")
        return 1

    tickers = [str(t) for t in cache["tickers"]]
    ticker = args.ticker.strip().upper()
    if ticker not in tickers:
        print(f"Unknown ticker {args.ticker!r}. Available: {', '.join(tickers)}")
        return 2
    j = tickers.index(ticker)

    try:
        res = backtest(cache["open"][:, j], cache["close"][:, j], args.short, args.long,
                       cost_bps=args.cost_bps, start=args.start)
    except ValueError as error:
        print(f"Error: {error}")
        return 2

    print(report(ticker, bool(cache["is_benchmark"][j]), cache["dates"], res,
                 args.short, args.long, args.cost_bps))
    return 0


if __name__ == "__main__":
    sys.exit(main())
