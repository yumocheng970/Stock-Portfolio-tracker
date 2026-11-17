# analytics_cpp: SMA crossover backtester (optional extension)

C1 is a Python **reference** backtester for a moving-average crossover strategy: one ticker, long or flat.
C2 (C++) must reproduce it: positions and trades exactly, metrics to about 1e-12.
That is why every rule below is written out in full and the code uses plain loops.

## Run (from the repo root, conda env `spt-cpp`)

```bash
conda activate spt-cpp
python -m analytics_cpp.build_cache                 # read-only DB -> analytics_cpp/data/prices.npz
python -m analytics_cpp.backtest_cli NVDA --short 20 --long 50
python -m analytics_cpp.backtest_cli NVDA --short 50 --long 200 --start 300 --cost-bps 5
python -m pytest analytics_cpp/tests -q
```

- **CLI options:** `--start` is the first window day as an index into the cache dates (default = `--long`).
  `--cost-bps` is the cost per entry or exit (default 0). `--cache` is another `.npz` file.
- **Exit codes:** 0 ok, 1 no cache, 2 unknown ticker or invalid windows.
- **Connection:** `build_cache` uses `SPT_DSN` (a libpq conninfo string) if set. Otherwise it reads the `DB_*`
  keys of the repo-root `.env`, like `etl/db.py`. The session is opened with `default_transaction_read_only=on`,
  checked with `SHOW`, and runs one SELECT.
- **Course tests:** the root `make test` does not collect these tests (`pytest.ini` has `testpaths = tests`).

| File | What it does |
|---|---|
| `build_cache.py` | read-only SELECT of open/close for all tickers → `data/prices.npz` (git-ignored); prints missing values per ticker |
| `prices_cache.py` | `save` / `load` of the cache (`np.load(allow_pickle=False)`) |
| `backtest_ref.py` | the reference backtester (pure functions, no IO) |
| `backtest_cli.py` | one ticker + windows → strategy vs buy-and-hold table |
| `tests/` | cache round trip + split check, hand-computed backtest, CLI |

## Data

- **Cache contents:** `dates` datetime64[D] [T], `tickers` [N] (sorted), `open` / `close` float64 [T, N]
  (NaN = no row), `is_benchmark` bool [N] (^GSPC), and `meta_json` (query, database, date range, created_at,
  price basis).
- **Current data:** T = 1469 days (2021-01-04 .. 2026-11-06), N = 26 (25 stocks + ^GSPC), no missing values.
- **Price basis:** `daily_price` has no adj_close column. The prices were loaded with yfinance
  `auto_adjust=False`, which makes them **split-adjusted but not dividend-adjusted**.
  So adj_open = open and adj_close = close.
- **Split check:** NVDA 2024-06-10 and AMZN 2022-06-06 show no jump. The largest daily move of any ticker is
  ORCL 2025-09-10 (+35.95%, earnings). The test checks that no daily move is beyond ±50%.

## Exact spec (C2 copies this)

**Inputs:**
- `open`, `close` (1-D float64, length T)
- `short`, `long` (int)
- `cost_bps` (float, default 0)
- `start` (int, default = long)

**Raises ValueError when:** short < 1; short >= long; T < long + 1; start < long; start > T − 1; any price is NaN
or <= 0; cost_bps < 0.

**SMA:** SMA_w[t] is undefined (NaN) for t < w − 1. Otherwise compute a fresh sum every day, then divide once:

```
s = 0.0
for k = t-w+1 .. t:   s = s + close[k]      # increasing k
sma = s / w
```

There is no rolling sum, so there is no running-sum drift. The cost is O(T·w), which is fine at T = 1469.

**Signal (at close t):** 1 if t >= long − 1 and SMA_short[t] > SMA_long[t] (strict), else 0.
During warm-up the signal is 0 (flat).

**Position (held on day t, set at the open):** pos[0] = 0, pos[t] = sig[t − 1]. The last day's signal is never
executed. Signals and positions are computed for all days.

**Window:** t0 = start (default long). The window is days t0 .. T − 1, with N = T − start returns.
- The day before t0 counts as **flat**. So if pos[t0] = 1, day t0 is an entry at open[t0].
- Trades = number of 0 → 1 entries inside the window.
- `start` lets a parameter sweep score every (short, long) pair on the same period.

**Daily return r[t], for t in t0 .. T − 1:** c = cost_bps / 10000, evaluated left to right exactly as written.

| prev → pos | case | r[t] |
|---|---|---|
| 0 → 1 | entry | `close[t] / open[t] - 1.0 - c` |
| 1 → 1 | hold | `close[t] / close[t-1] - 1.0` |
| 1 → 0 | exit | `open[t] / close[t-1] - 1.0 - c` |
| 0 → 0 | flat | `0.0` |

**Equity:** E = 1.0 at the open of t0, then E = E * (1.0 + r[t]) at each close. A position still open on the last
day is marked at the last close: no forced exit and no exit cost.

**Metrics (over the N window returns):**
- total = E_final − 1.0
- annualized = `pow(E_final, 252.0 / N) - 1.0`
- Sharpe:
  - mean = loop sum / N
  - var = loop sum of (r − mean)·(r − mean) / (N − 1)
  - result = mean / sqrt(var) · sqrt(252.0), with rf = 0
  - returns 0.0 if N < 2 or the std is exactly 0.0
- max drawdown: peak starts at 1.0 (starting capital), peak = max(peak, E), dd = 1.0 − E / peak.
  The result is the max dd as a positive fraction.

**Buy-and-hold:** the same return code with pos = 1 on every window day. It enters at open[t0] and holds to the
last close. **When cost_bps > 0, buy-and-hold also pays the entry cost on day t0** (it has no exit).

**Floating point:**
- **No `sum()`:** every sum is an explicit loop in a fixed order. Python's built-in `sum()` is not used, because
  since Python 3.12 it uses compensated (Neumaier) summation for floats, which a plain C++ loop would not
  reproduce.
- **C2 compiler flags:** build with `-ffp-contract=off` and no `-ffast-math`, so `a * b + c` is not fused into one
  FMA and no operations are reordered.
- **Tolerance:** `pow` is not correctly rounded in every libm. That is why the metrics only need to match to
  ~1e-12, while the positions must match exactly.

## Explanation with a tiny example

**English.** Two moving averages follow the closing price: a short one (here 2 days) and a long one (3 days).
- **The rule:** when the short one is above the long one, the trend is up. We decide at the close and buy at the
  next morning's open. When it drops back to or below the long one, we sell at the next open.
- **Daily returns:** on a buying day we earn close/open; on a holding day close/previous close; on a selling day
  open/previous close; on a flat day nothing.
- **Equity:** multiplying (1 + daily return) day by day gives the equity curve.

Example: the test's 10-day series, window from day 3.

| t | open | close | SMA2 | SMA3 | signal | position | case | return | equity |
|---|---|---|---|---|---|---|---|---|---|
| 2 | 11.5 | 12 | 11.5 | 11 | 1 | 0 | (before window) | | |
| 3 | 12.5 | 11 | 11.5 | 11.33 | 1 | 1 | entry | 11/12.5 − 1 = −0.12 | 0.88 |
| 4 | 10.5 | 10 | 10.5 | 11 | 0 | 1 | hold | 10/11 − 1 | 0.80 |
| 5 | 10.5 | 11 | 10.5 | 10.67 | 0 | 0 | exit | 10.5/10 − 1 = 0.05 | 0.84 |
| 6 | 11 | 12 | 11.5 | 11 | 1 | 0 | flat | 0 | 0.84 |
| 7 | 12.5 | 13 | 12.5 | 12 | 1 | 1 | entry | 13/12.5 − 1 = 0.04 | 0.8736 |
| 8 | 12.5 | 12 | 12.5 | 12.33 | 1 | 1 | hold | 12/13 − 1 | 0.8064 |
| 9 | 11.5 | 11 | 11.5 | 12 | 0 | 1 | hold | 11/12 − 1 | 0.7392 |

- **Strategy:** total −26.08%, 2 trades, max drawdown 26.08%.
- **Buy-and-hold:** buys at 12.5 on day 3 and holds to 11, so −12%.
- **Last day:** the signal on day 9 (sell) comes after the last close, so it is never executed.

**中文。** 用收盘价计算两条均线：短均线（这里 2 天）和长均线（3 天）。
- **规则**：收盘时如果短均线严格高于长均线，就判定为上涨趋势，在下一个交易日开盘买入；短均线回落到长均线或其下方时，在下一个开盘卖出。
- **每日收益**：买入当天收益 = 收盘/开盘 − 1；持有日 = 收盘/前收盘 − 1；卖出当天 = 开盘/前收盘 − 1；空仓日为 0。
- **净值**：每天把 (1 + 当日收益) 连乘起来得到净值曲线，起点为 1.0。
- **例子**：见上表。第 3 天开盘 12.5 买入，收盘 11，收益 −12%，净值 0.88；第 5 天开盘卖出；第 7 天再次买入；
  最后一天的卖出信号在最后一个收盘之后，不执行，持仓按最后收盘价计值。最终净值 0.7392（−26.08%），共 2 笔交易。
  同一区间的买入持有：第 3 天开盘 12.5 买入，持有到收盘 11，收益 −12%。
- **start 参数**：让参数扫描时所有 (short, long) 组合都在同一时间段比较；窗口前一天视为空仓。

## Limitations and decisions

- **Price return only, excludes dividends.** This does not cancel out between the two sides.
  - Buy-and-hold is always long, so it misses every dividend.
  - The strategy is flat part of the time, so it misses fewer.
  - Ignoring dividends therefore understates buy-and-hold slightly more than the strategy: a small bias in the
    strategy's favor, larger for high-yield stocks (KO, JNJ, XOM, CVX, PG).
- **Long or flat, one ticker, whole position.** There is no shorting, no position sizing and no slippage model
  beyond `cost_bps`. Trades are filled at the open price exactly.
- **SMA by fresh sum per day**, chosen so C2 can copy it bit for bit. A rolling sum would be faster but adds a
  running-sum rounding path that both versions would have to match exactly.
- **t0 = start (default long):** the first day a defined signal can be executed. The day before t0 counts as flat,
  so a position that is open when the window starts becomes an entry (and pays the cost).
- **Buy-and-hold pays the entry cost** when cost_bps > 0, because it uses the same return function.
- **Annualized return over very short windows is extreme.** In the 10-day example the exponent is 252/7 = 36,
  which gives −99.998%. It is only meaningful over long windows.
