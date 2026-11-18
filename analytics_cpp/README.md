# analytics_cpp: SMA crossover backtester (optional extension)

C1 is a Python **reference** backtester for a moving-average crossover strategy: one ticker, long or flat.
C2 (C++) must reproduce it: positions and trades exactly, metrics to about 1e-12.
C3 runs a parameter sweep (every (short, long) pair on all 25 stocks) four ways, pure Python, NumPy, C++ and
multithreaded C++, with bit-identical results, and benchmarks them (see "C3" below).
That is why every rule below is written out in full and the code uses plain loops.

## Run (from the repo root, conda env `spt-cpp`)

```bash
conda activate spt-cpp
python -m analytics_cpp.build_cache                 # read-only DB -> analytics_cpp/data/prices.npz
python -m analytics_cpp.backtest_cli NVDA --short 20 --long 50
python -m analytics_cpp.backtest_cli NVDA --short 50 --long 200 --start 300 --cost-bps 5
python -m pytest analytics_cpp/tests -q
python -m analytics_cpp.bench_sweep --quick             # C3 benchmark smoke test (about 30 s, writes nothing)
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
| `tests/` | cache round trip + split check, hand-computed backtest, CLI, C++ parity, sweep parity |
| `CMakeLists.txt`, `src/` | C2 + C3: the C++17 backtester and sweep, and their pybind11 module (see "C2", "C3") |
| `sweep_grid.py` | C3: the ONE definition of the sweep grid, start, cost and pair order |
| `sweep_ref.py`, `sweep_numpy.py` | C3: the pure-Python and NumPy sweeps |
| `bench_sweep.py` | C3: the benchmark → `results/bench_sweep.md` + `.json` (committed), `data/sweep_full_cpp.npz` (git-ignored) |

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

## C2: the C++ version (pybind11)

C2 is a C++17 copy of `backtest_ref.py`, with the same rules, loops and order of operations. It is called from Python
as `analytics_cpp._backtest_cpp.backtest(open, close, short, long, cost_bps=0.0, start=None)` and returns a dict with
the same fields as the Python `Result`.

**Speed:** a single backtest is not benchmarked. Speed is measured in C3, for the whole sweep.

### Build and test (repo root, conda env `spt-cpp`)

```bash
cmake -S analytics_cpp -B analytics_cpp/build -G Ninja -DCMAKE_BUILD_TYPE=Release && cmake --build analytics_cpp/build
python -m pytest analytics_cpp/tests -q
```

- **Output:** `analytics_cpp/_backtest_cpp.cpython-312-x86_64-linux-gnu.so`, next to `__init__.py`, so
  `from analytics_cpp import _backtest_cpp` works.
- **Git:** `build/` and `*.so` are git-ignored. Rebuild after every change to `src/`.

### Files and design

| File | What it does |
|---|---|
| `src/backtest.hpp` | `struct Metrics`, `struct Result` (the same fields as Python), and the `backtest(...)` declaration |
| `src/backtest.cpp` | the core. Each Python function has a `static` twin with the same name (`sma`, `signals`, `positions`, `window_returns`, `equity_curve`, `compute_metrics`, `count_entries`, `check_prices`) |
| `src/bindings.cpp` | the pybind11 module. It only **converts**: NumPy → pointer + length, `None` → `long`, `Result` → dict |
| `CMakeLists.txt` | one target `_backtest_cpp` (C2 and C3 sources) and its compiler flags |
| `tests/test_cpp_parity.py` | runs C1 and C2 on the same inputs and compares the bits |

- **The core has no pybind11 and no Python.**
  - It takes `const double*` prices plus their lengths, so it could be called from any C++ program.
  - Every rule (validation, SMA, returns, metrics) lives in the core, so the binding has no logic to explain.
- **`short` and `long` are C++ keywords.** The C++ names are `short_win` / `long_win`; Python still calls them
  `short=` / `long=` (`py::arg("long")`).
- **Errors:** the core throws `std::invalid_argument` for the same inputs as Python's ValueError, and pybind11
  turns it into `ValueError`. A float window (`short=2.5`) is a `TypeError` in both, because pybind11's `int`
  conversion rejects floats like `operator.index` does.
- **Validation order:** the binding checks `ndim` for both arrays first. After that the order is the same as
  Python's. Every case is a ValueError either way.

### How NumPy arrays reach C++

- The parameter type is `py::array_t<double, c_style | forcecast>`.
- **No copy:** a 1-D, contiguous float64 array is passed as is. C++ reads NumPy's own buffer through
  `const double*`. `const` means C++ can only read it; `test_inputs_unchanged` checks the inputs keep the same bits.
- **One copy:** anything else is first converted by pybind11 into a new contiguous float64 array. That includes a
  Python list, an int array, and a strided column such as `cache["close"][:, j]` (the real-cache test uses
  this path). The copy is O(T) and the backtest is O(T·w).
- **Pointer lifetime:** the pointer is used only during the call and is never stored.
  - The `array_t` parameter holds a reference to the array (the caller's or the converted copy) until
    `backtest_py` returns, so the buffer cannot be freed while C++ reads it.
  - The GIL is held the whole time, so no Python code can change the array in between.
- **Outputs:** the core returns `std::vector`s, and the binding copies each one into a new NumPy array that
  Python owns. The prices and returns become float64; `signal` and `position` become int64, the same dtype as
  Python's `np.array(list_of_int)`. One O(T) copy and no lifetime tricks.

### Numerics: why the bits are the same

| Possible difference | What prevents it |
|---|---|
| `a * b + c` fused into one FMA (one rounding instead of two) | `-ffp-contract=off`. `CMAKE_CXX_EXTENSIONS OFF` gives `-std=c++17`; `-std=gnu++17` would make GCC default to `-ffp-contract=fast` |
| Reordered or vectorized sums | no `-ffast-math` and no `-O3`, only `-O2`. GCC never reassociates floating-point sums without `-fassociative-math`. All sums are plain `for` loops in increasing index order (no `std::accumulate` / `std::reduce`) |
| Link-time re-optimization | no LTO: `CMAKE_INTERPROCEDURAL_OPTIMIZATION OFF` (pybind11 would otherwise add `-flto=auto`) |
| Different grouping | each expression keeps Python's left-to-right grouping: `close[t] / open[t] - 1.0 - c`, `mean / std_dev * std::sqrt(252.0)`, `1.0 - e / peak` |
| Python's `sum()` | C1 never uses it: since Python 3.12 `sum()` of floats uses compensated (Neumaier) summation, which a plain C++ loop would not reproduce. Both sides use explicit loops |
| 80-bit x87 intermediates | x86-64 uses SSE2 doubles, one rounding per operation, like CPython |
| NaN | `std::numeric_limits<double>::quiet_NaN()` has the same bits as `math.nan` |

The real compile line (from `ninja -v`):
`g++ ... -O2 -std=c++17 -fPIC -fvisibility=hidden -Wall -Wextra -Wpedantic -ffp-contract=off -c ...`

### math.pow mirroring

- **The difference:** Python's `math.pow` raises where C++ `std::pow` returns a value.
  - Negative base with a non-integer exponent: Python raises ValueError "math domain error"; C++ returns NaN.
  - Result too large: Python raises OverflowError "math range error"; C++ returns inf.
- **The fix:** `python_pow` (in `src/pymath.hpp` since C3, shared with `sweep.cpp`) copies CPython's rule. For a finite, non-zero base:
  - a NaN result → `std::domain_error`, which pybind11 turns into ValueError;
  - an inf result → `std::overflow_error`, which pybind11 turns into OverflowError.
- **Tested cases:**
  - cost 20000 bps (equity < 0) with N = 5 (exponent 50.4) → ValueError in both.
  - The same with N = 7 (exponent 36, an integer) → a valid number in both, with the same bits.
  - Buy-and-hold equity 100 with N = 1 (100^252) → OverflowError in both.

### How parity is tested (`tests/test_cpp_parity.py`)

- **Comparison:** `compare(...)` runs C1 and C2 on the same inputs.
  - The floats are compared as **64-bit patterns** (`view(np.uint64)`, `struct.pack("<d")`). That is stricter
    than `==`: NaN positions and `-0.0` vs `0.0` count too.
  - signal, position (values and dtype), t0, trades and n_days must be exactly equal.
- **Cases (692 parity tests):**
  - The C1 hand series as Python lists: the worked example, cost 10, start 4, start 6.
  - 664 random walks (contiguous float64 arrays, the no-copy path):
    - T ∈ {11, 12, 60, 300}, windows from {1, 2, 3, 5, 10, 20, 50};
    - start ∈ {long, long + 7, T − 1}, cost ∈ {0, 2.5, 10, 50} bps;
    - T = 11 with long = 10 gives N = 1, which checks the Sharpe "N < 2" branch.
  - The real cache: all 25 stocks × (5, 20), (20, 50), (50, 200), (20, 50, start 300), (50, 200, start 300,
    5 bps), as strided columns (the copy path). These skip if `prices.npz` is missing, like `test_cache.py`.
  - The same ValueError cases as C1 (plus NaN cost, a negative price and a 2-D input), the TypeError for a float
    window, the three math.pow cases, and a +inf price.
    - +inf passes the "> 0" check in both versions; the equity becomes `inf`, then `nan`, with the same bits.
  - Contiguous inputs are bitwise unchanged after the call.
- **Not built:** if the module is missing, every parity test shows as ERROR with the build command. Nothing is
  skipped.
- **Results:** every value is bitwise equal in every tested case, **including annualized: 1588 of 1588**
  metrics dicts (strategy and buy-and-hold), so the worst relative difference is 0.0.
  - The test still allows annualized a 1e-12 relative difference, because `pow` is not guaranteed to round the
    same way in every libm. Python and C++ use the same libm here, but that may not hold on another platform.

### 中文说明

- **作用**：C2 用 C++17 把 `backtest_ref.py` 逐行重写，规则、循环和运算顺序完全相同，通过 pybind11 供 Python 调用，返回与
  Python `Result` 字段相同的 dict。单次回测的速度没有单独测量；速度在 C3（整个参数扫描）中测量。
- **分层**：`backtest.cpp` 是纯 C++ 核心，不含 pybind11，所有规则都在这里；`bindings.cpp` 只做转换：
  NumPy 数组 → 指针 + 长度，`None` → `long`，结果 → dict。
- **数组传递**：
  - 连续的一维 float64 数组**不复制**，C++ 通过 `const double*` 直接只读 NumPy 的内存；
  - 列表、整数数组、跨步切片（如 `close[:, j]`）由 pybind11 **复制一次**，转成连续 float64 数组；
  - 指针只在本次调用中使用、从不保存；参数对象在函数返回前一直持有数组的引用，并且全程持有 GIL，所以内存不会被释放或修改；
  - 输出的 `std::vector` 复制进 Python 拥有的新 NumPy 数组。
- **为什么结果逐位相同**：
  - 用 ISO `-std=c++17` 而不是 `gnu++17`（GNU 模式默认会把乘加融合成 FMA），并加 `-ffp-contract=off`；
  - 不用 `-ffast-math`、`-O3` 和 LTO；
  - 所有求和都是按下标递增的显式循环，表达式的结合顺序与 Python 相同；
  - Python 3.12 的 `sum()` 对浮点数使用补偿求和，所以 C1 不使用 `sum()`。
- **math.pow 对齐**：Python 的 `math.pow` 在负底数配非整数指数时抛 ValueError，溢出时抛 OverflowError；`std::pow` 只返回
  NaN / inf。`python_pow` 按 CPython 的规则抛出相同的异常。
- **测试方法**：同一输入分别跑 C1 和 C2，按 64 位比特比较所有浮点结果（NaN 位置和 ±0 也必须一致），覆盖手算序列、664 组随机参数、
  25 只股票的真实数据、所有非法输入、math.pow 的三种情况和 +inf 价格。结果：所有值在所有测试情况下逐位相同，annualized 也是
  1588/1588。测试仍允许 annualized 有 1e-12 的相对误差，因为不同平台的 libm 不保证 `pow` 的舍入相同。

### C2 limitations

- **Platform:** tested only on x86-64 Linux, with GCC 15.3 and the conda-forge libm. On another compiler or libm,
  the bit equality of annualized is not guaranteed (that is why the tolerance stays).
- **Big integers:** a Python int too large for a C++ `int` (as `short`, `long` or `start`) is a TypeError from
  pybind11, where Python would raise ValueError.
- **Arrays:** longer than `INT_MAX` days → ValueError.
- **Speed:** measured only for the whole sweep (C3), not for a single backtest.

## C3: parameter sweep, four bit-identical versions

C3 scores every (short, long) pair of a grid on all 25 stocks (^GSPC excluded) over the same window, and does it
four ways: pure Python, NumPy, C++ on 1 thread and C++ on many threads. All four return **bit-identical** results.
The benchmark times them on one machine.

### What the sweep computes

- **The grid lives in one module:** `sweep_grid.py`. Every version, the tests and the benchmark take their pairs,
  start and cost from it.

| grid | shorts | longs | pairs P (short < long) | backtests (x 25 stocks) | windows |
|---|---|---|---|---|---|
| full | 5..100 step 1 | 50..300 step 1 | 22,770 | 569,250 | 296 |
| benchmark | 5..100 step 5 | 50..300 step 5 | 954 | 23,850 | 60 |
| small (tests) | 5, 20, 50 | 50, 100, 300 | 8 | 200 | 5 |

- **Fixed for every pair:** `START = 300` (window days 300..1468, N = 1169 returns) and `COST_BPS = 0`.
  The same window for every pair is what makes the pairs comparable.
- **Pair order:** `for s in shorts: for l in longs: if s < l`. Pair p is `(pair_short[p], pair_long[p])`.
- **The call** (the same in all four versions):
  `sweep(open[T, 25], close[T, 25], pair_short[P], pair_long[P], start, cost_bps)`. C++ also takes
  `n_threads` (None or 0 = all hardware threads).
- **The result:** a dict of `[25, P]` arrays. `total_return, annualized, sharpe, max_drawdown` are float64;
  `trades, n_days` are int64. Only the strategy metrics are computed, no buy-and-hold.
- **Rules:** the same as C1 (see "Exact spec"). Every pair is checked like `backtest()` (same order and messages)
  before any work starts, so one bad pair rejects the whole grid.

### The shared-prefix SMA (the same in all four versions)

- **C1:** computes SMA_w on day t with a fresh sum: `s = 0.0`, then add `close[a], close[a+1], ...,
  close[a+w-1]` with a = t − w + 1, then divide once by w.
- **The observation:** for a fixed start day a, the first w − 1 additions of window w are exactly the whole sum of
  window w − 1. So all windows can share one pass:

```
s[a] = 0.0 for every a
for L = 1 .. max window:
    s[a] = s[a] + close[a + L - 1]      # for every a: one more price
    if L is a needed window:
        SMA_L[a + L - 1] = s[a] / L
```

- **Tiny example**, close = [10, 11, 12]:
  - L = 1: s = [10, 11, 12].
  - L = 2: s = [21, 23, ·], so SMA_2 = [nan, 10.5, 11.5].
  - L = 3: s[0] = 33, so SMA_3[2] = 11.0.
  - These are the same additions C1 does (`0.0 + 10 + 11 + 12`, then `/ 3`).
- **Why it is bit-identical:** every SMA value gets the same additions, in the same order, from the same
  starting 0.0, then the same single division. Each IEEE-754 operation has exactly one correctly rounded result, so
  the same operations give the same bits.
  - Tested: windows 5..300 x 25 stocks in all three implementations, bitwise against `backtest_ref.sma`.
- **Cost:** O(T · max window) instead of O(T · sum of windows). For the full grid that is 300 passes instead of
  45,140 per stock; in NumPy, 0.09 s instead of 0.76 s for all windows (pilot).
  The idea is also the reason all four versions use it: the benchmark compares implementations of the SAME
  algorithm.
- **Signal days only:** NumPy and C++ keep the SMA only on days start−1 .. T−2. Those are the only signals that
  become a position inside the window. C1's "t ≥ long − 1" always holds there, because start ≥ long.

### The four versions

| version | file | how a pair is scored |
|---|---|---|
| pure Python | `sweep_ref.py` | per stock: `sma_shared`, then C1's own helpers (`signals`, `positions`, `window_returns`, `equity_curve`, `count_entries`, `compute_metrics`), unchanged |
| NumPy | `sweep_numpy.py` | per (stock, long window): all shorts of that long at once, arrays `[k shorts, D days]` |
| C++, 1 thread | `src/sweep.cpp` | one metrics-only loop per (stock, pair), no per-pair allocation |
| C++, n threads | `src/sweep.cpp` | the same loop; the items are split over `std::thread`s |

All four precompute, once per stock, C1's three candidate returns for every window day (they do not depend on the
pair): entry `close[t] / open[t] - 1.0 - c`, hold `close[t] / close[t-1] - 1.0`,
exit `open[t] / close[t-1] - 1.0 - c`. Pure Python gets them inside `window_returns`.

### NumPy: how it stays bit-identical

- **Only elementwise float64 operations** (`+ - * /`, `np.sqrt`, `>`, `np.where`). Each element is rounded once,
  exactly like one Python float operation. SIMD does not change the result of an elementwise operation.
  `np.sqrt` is correctly rounded, like `math.sqrt`.
- **Sums with `np.add.accumulate`, never `np.sum`.**
  - `accumulate` is strictly sequential: `out[i] = out[i-1] + a[i]`, the same as C1's `for x in r: s = s + x`.
  - `np.sum` / `np.mean` / `np.std` / `np.dot` use pairwise or blocked summation: (a+b)+(c+d) instead of
    ((a+b)+c)+d, which rounds differently.
  - The product for equity is `np.multiply.accumulate(1.0 + r)`. Its first value `1.0 + r0` equals C1's
    `1.0 * (1.0 + r0)` exactly.
- **−0.0:** C1 starts its sum at `s = 0.0`, and accumulate starts at `r0` instead. The two differ only if
  r0 = −0.0 (because 0.0 + (−0.0) = +0.0). So `r0` is first replaced by `0.0 + r0`. This changes nothing else:
  r is used afterwards only in `(r - mean) * (r - mean)`, where the sign of a zero disappears in the square.
- **`np.fmax`, not `np.maximum`, for peak and max drawdown.** C1's `if e > peak: peak = e` and
  `if dd > max_dd` skip a NaN. `fmax` skips NaN too, while `maximum` would pass it on.
  - This matters only with a +inf price (inf · 0 = NaN). The test `test_numpy_infinite_price_nan_path` fails with
    `maximum`.
- **`math.pow` per Python float:** `annualized` is `math.pow(e, 252.0 / N) - 1.0` for each result, so it raises
  the same `ValueError` / `OverflowError` as C1.
- **Integers:** trades = `np.count_nonzero(entry)`. Integer counting is exact in any order.
- **Warnings:** the computation runs under `np.errstate(over="ignore", invalid="ignore")`, because Python floats
  give inf / NaN silently.
- **The batch shape:** per (stock, long), `[k, D]`, is within ~2% of the fastest bitwise-identical shape measured
  (chunks of 64 gathered rows, 12.53 s vs 12.73 s, overlapping min/max). It is kept because it needs no gathers.
  The table is under "Results". The cause of the slower shapes was not investigated.

### C++: the threading design

- **The core** (`src/sweep.hpp/.cpp`) has no pybind11. It reads row-major `[T, N]` prices through
  `const double*`.
- **Two phases**, each run by n `std::thread`s and finished with `join()` before the next one starts:
  1. **Per stock:** copy the strided column into a contiguous vector, compute the three candidate returns, and
     compute the SMAs (`sma_signal_days`, shared prefix). Thread k takes stocks k, k + n, k + 2n, ….
     This phase is small, so an uneven split (25 stocks over 16 threads) costs little.
  2. **Per (stock, pair) item,** item = stock · P + pair (the output index):
     - Thread k gets the **contiguous range** `[total·k/n, total·(k+1)/n)`. Every item costs about the same (D days,
       the same work per day), so equal ranges keep the threads equally busy.
     - Per item, `score_pair` does one loop over the window days in C1's order: signal → case → r, e, sum, peak,
       drawdown, trades. A second loop over r gives the variance.
     - r lives in a scratch buffer that is allocated **once per thread**, not per pair.
- **No locks:** each item writes only its own output slots, `out.xxx[item]`. Different threads never write the same
  element, so the result does not depend on the thread count.
  - Tested: 1, 2, 3, 7 and 16 threads are bitwise identical on the full grid. More threads than items is cut to
    the number of items.
- **First error wins:**
  - An exception must not leave a thread (that ends the program). Each thread catches its first error into a
    `std::exception_ptr` and stops.
  - After `join()`, the main thread rethrows the error of the first thread (lowest k) that has one. The ranges are
    in increasing order, so that is the smallest failing item: the same error sweep_ref (and 1 thread) raises.
  - Tested with two stocks, one overflowing and one with a domain error, in both orders and with 1, 2 and 16
    threads.
- **GIL released:**
  - The binding checks the shapes and converts the pair lists to `std::vector<int>` while it holds the GIL.
  - Then it runs `sweep()` inside `{ py::gil_scoped_release release; ... }`. The GIL is taken back at the closing
    brace, also when `sweep()` throws.
  - The `open` / `close` parameters keep the arrays alive during the call.
- **Numerics:** the same as C2. `-O2 -std=c++17 -ffp-contract=off`, no `-ffast-math`, no LTO. `python_pow` comes
  from `src/pymath.hpp`.

### Build, test and benchmark (repo root, conda env `spt-cpp`)

```bash
cmake -S analytics_cpp -B analytics_cpp/build -G Ninja -DCMAKE_BUILD_TYPE=Release && cmake --build analytics_cpp/build
python -m pytest analytics_cpp/tests -q                    # 840 tests, about 40 s (121 in test_sweep.py)
python -m analytics_cpp.bench_sweep --quick                # bench grid, 1 run, writes nothing (about 30 s)
python -m analytics_cpp.bench_sweep --batch-shapes         # the full benchmark (about 35 min)
```

- **Timed region:** one sweep call on the already-loaded `[T, 25]` arrays, from the call to the returned dict. It
  includes:
  - the version's own input checks and conversion (`tolist`, transpose, column copy);
  - the SMA precompute;
  - all (stock, pair) backtests;
  - building the output arrays.

  Not timed: loading the cache, imports, the warm-up, the bitwise checks.
- **Per version:** 1 untimed warm-up, then 5 timed runs (`time.perf_counter`). The report gives median, min and max;
  speedups are ratios of medians.
- **Before any timing:** the warm-up result must be bitwise identical to the pure-Python result on the same grid,
  and every timed run is checked again. Otherwise the script stops without reporting.
- **Refuses** to run if the `.so` is older than `src/` or `CMakeLists.txt`.
- **Records the environment:** CPU, cores, nproc, WSL, kernel, Python, NumPy, g++, the real compile flags (from
  `build/compile_commands.json`) and the git HEAD.
- **Writes** `results/bench_sweep.md` and `.json` (committed), and the full-grid C++ results to
  `data/sweep_full_cpp.npz` (git-ignored, for C4).

### Results (`results/bench_sweep.md`, git HEAD b434c67)

**Machine:**
- AMD Ryzen 7 260 laptop CPU, 8 physical cores x 2 threads (SMT), nproc 16;
- WSL2 (kernel 6.6.87.2) on Windows 11 (build 26200, checked manually; not recorded by the benchmark script);
- Python 3.12.16, NumPy 2.5.5, g++ 15.3.0 (conda-forge).

The CPU frequency was not pinned and other Windows processes were not stopped.

**Headline (full grid, 569,250 backtests):**
- C++ on 1 thread is **10.7x** faster than the fastest bitwise-identical NumPy version (12.527 s), and **57x**
  faster on 16 threads.
- Against pure Python (176 s) it is 151x and 802x.

Full grid:

| version | threads | median (s) | min (s) | max (s) | vs fastest NumPy shape (12.527 s) | vs sweep_numpy.sweep | vs pure Python |
|---|---|---|---|---|---|---|---|
| pure Python | 1 | 176.023 | 175.734 | 183.907 | 0.07x | 0.07x | 1.0x |
| NumPy (`sweep_numpy.sweep`) | 1 | 12.841 | 12.648 | 12.952 | 0.98x | 1.0x | 13.7x |
| C++ | 1 | 1.167 | 1.152 | 1.174 | **10.7x** | 11.0x | 150.8x |
| C++ | 16 | 0.219 | 0.207 | 0.232 | **57.1x** | 58.5x | 801.9x |

Thread scaling, C++, full grid:

| threads | median (s) | min (s) | max (s) | speedup vs 1 thread | speedup / threads |
|---|---|---|---|---|---|
| 1 | 1.167 | 1.152 | 1.174 | 1.00x | 1.00 |
| 2 | 0.597 | 0.591 | 0.638 | 1.95x | 0.98 |
| 4 | 0.400 | 0.312 | 0.413 | 2.91x | 0.73 |
| 8 | 0.247 | 0.220 | 0.258 | 4.72x | 0.59 |
| 16 | 0.219 | 0.207 | 0.232 | 5.32x | 0.33 |

Benchmark grid (secondary; here the NumPy speedup is against `sweep_numpy.sweep`, because the shapes were measured
on the full grid only):

| version | threads | median (s) | min (s) | max (s) | vs NumPy | vs pure Python |
|---|---|---|---|---|---|---|
| pure Python | 1 | 7.737 | 7.684 | 8.297 | 0.2x | 1.0x |
| NumPy | 1 | 1.239 | 0.590 | 1.252 | 1.0x | 6.2x |
| C++ | 1 | 0.0641 | 0.0628 | 0.0657 | 19.3x | 120.7x |
| C++ | 16 | 0.0138 | 0.0121 | 0.0140 | 89.8x | 561.0x |

NumPy batch shapes (full grid, all bitwise identical to pure Python):

| batch shape | median (s) | min (s) | max (s) |
|---|---|---|---|
| per (stock, long) `[k, D]` (`sweep_numpy.sweep`) | 12.733 | 12.607 | 12.845 |
| per long, all stocks `[k, N, D]` | 19.687 | 19.496 | 19.977 |
| chunks of 32 gathered rows | 12.855 | 12.720 | 13.031 |
| chunks of 64 gathered rows (fastest) | 12.527 | 12.490 | 12.719 |
| chunks of 128 gathered rows | 13.389 | 13.224 | 14.337 |
| chunks of 256 gathered rows | 14.822 | 14.656 | 15.172 |
| chunks of 1024 gathered rows | 23.005 | 22.706 | 23.225 |
| chunks of 4096 gathered rows | 27.348 | 26.675 | 27.555 |

**Reading the numbers:**
- **Grid size:** the benchmark grid is small (C++ needs milliseconds), so its speedups are less reliable than the
  full grid's. Its NumPy times also vary a lot (min 0.590 s, median 1.239 s). The full grid is the headline.
- **Shape ranking:** in an earlier, separate measurement (3 runs, during development), chunks of 128 rows took
  48–52 s. That did not reproduce here (13.4 s). So the ranking of NumPy shapes is not stable between sessions;
  only this one controlled run is reported.
- **NumPy vs pure Python** is only 13.7x. Each NumPy batch is small (k ≤ 96 shorts x 1169 days), and every batch
  runs about 20 separate whole-array passes (where, accumulate, divide, …). Per backtest, C++ does all of that in
  one loop over the days, with no temporary arrays.

### Thread scaling: likely causes (NOT profiled)

From 1 to 2 threads the speedup is almost linear (1.95x). After that it flattens: 4.72x at 8 threads (= the
physical cores) and 5.32x at 16. Nothing was profiled, so these are likely causes, not measured ones:

1. **Laptop frequency boost.** With 1–2 busy cores, a mobile Ryzen runs at a higher clock than with all 8 busy
   (power and thermal limits). So each thread does less work per second as more cores are in use.
2. **SMT.** 16 threads run on 8 cores; two threads on one core share its execution units. The per-day loop is a
   chain of dependent floating-point operations (`e = e * (1.0 + x)`, `e / peak`), so the second thread can only
   use the core's idle cycles. From 8 to 16 threads the gain is 1.13x.
3. **Serial parts (Amdahl's law).** Some work is not split or is split unevenly:
   - the input checks;
   - phase 1, where 25 stocks over 16 threads means some threads do 2 stocks while others wait;
   - starting and joining two rounds of threads;
   - the binding's single-threaded copy of 6 x 569,250 values into NumPy arrays.

   At 0.22 s per run, a few tens of milliseconds of serial work already limit the speedup noticeably.
4. **Noise.** WSL2 and Windows schedule other work on the same cores: the 4-thread runs range from 0.312 to
   0.413 s.

### C3 limitations

- **Benchmarked only at cost 0 and start 300.** Other costs and starts are covered by the parity tests (random
  stocks, costs 0 / 2.5 / 10 / 50 bps), not timed.
- **One machine, one session, 5 runs.** The frequency was not pinned and the machine was not idle, so the
  numbers are for this laptop under WSL2, not general.
- **Bit equality** is verified on this platform only (x86-64, GCC 15.3, the conda-forge libm, NumPy 2.5.5). The
  elementwise operations are correctly rounded everywhere, but `pow` (annualized) may round differently in
  another libm, as in C2.
- **Argument order in C++:** pybind11 converts the arguments before the shape checks run. So with a float window
  AND a bad shape, C++ raises TypeError where Python raises ValueError. The same holds for Python ints too large
  for a C++ `int` (as in C2).
- **GIL released:** the caller must not change the input arrays from another Python thread during a C++ sweep call.
- **Memory:** NumPy and C++ keep every needed SMA on the window days for all stocks at once:
  25 x 296 x 1169 doubles ≈ 69 MB for the full grid.
- **On an error,** the other threads finish their own ranges first (wasted work, only on the error path).

### 中文说明

- **作用**：对 25 只股票，在同一窗口（第 300 天起，费用 0）上计算所有 (short, long) 参数组合的策略指标。
  - 全网格 22,770 对 × 25 = 569,250 次回测；基准网格 954 对。
  - 网格只在 `sweep_grid.py` 中定义一次。
  - 四个版本（纯 Python、NumPy、C++ 单线程、C++ 多线程）的结果逐位相同。
- **共享前缀 SMA**：固定起点 a 时，窗口 w 的前 w−1 次加法正好就是窗口 w−1 的全部和。
  - 所以一次遍历 L = 1..300，每步对每个起点再加一个价格；L 是需要的窗口时除以 L。
  - 每个 SMA 的加法与 C1 完全相同、顺序相同，所以逐位相等（窗口 5..300 × 25 只股票，三种实现都已测试）。
- **NumPy 的逐位规则**：
  - 只用逐元素运算（每个元素只舍入一次）。
  - 求和用 `np.add.accumulate`（严格顺序累加），不用 `np.sum`（成对求和，舍入不同）。
  - 第一项先做 `0.0 + r0`，以处理 −0.0。
  - 峰值和回撤用 `np.fmax`，因为它与 C1 一样跳过 NaN。
  - 年化收益对每个结果单独调用 `math.pow`，异常也相同。
- **C++ 多线程**：分两个阶段，每个阶段结束都 `join`。
  - 阶段一按股票；阶段二把（股票，参数对）任务按连续区间平均分给各线程。
  - 每个任务只写自己的输出位置，不需要锁，结果与线程数无关。
  - 线程内捕获异常，`join` 之后重新抛出编号最小的错误（与单线程相同）。
  - 计算期间释放 GIL。
- **结果**（AMD Ryzen 7 260 笔记本，8 核 16 线程，WSL2）：全网格上 C++ 单线程比最快的 NumPy 版本快 10.7 倍，
  16 线程快 57 倍；相对纯 Python（176 秒）分别快 151 倍和 802 倍。
- **线程扩展**（未做性能剖析，只是可能原因）：2 线程接近线性（1.95 倍），8 线程 4.72 倍，16 线程 5.32 倍。可能原因：
  - 笔记本 CPU 多核同时工作时频率降低；
  - SMT 的两个线程共享一个核心的执行单元，而循环是相互依赖的浮点运算链；
  - 串行部分（输入检查、阶段一分配不均、线程创建、把结果复制成 NumPy 数组）；
  - WSL2 / Windows 的调度噪声。
- **局限**：
  - 只在一台机器、一次会话中测量，频率未固定；
  - 逐位相同只在本平台验证；
  - 基准网格太小，结论以全网格为准；
  - NumPy 批形状的排名在不同会话之间不稳定。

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
