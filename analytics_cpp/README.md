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
| `tests/` | cache round trip + split check, hand-computed backtest, CLI, C++ parity |
| `CMakeLists.txt`, `src/` | C2: the C++17 backtester and its pybind11 module (see "C2" below) |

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

**Performance has NOT been measured yet.** That is step C3. This section makes no speed claims.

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
| `CMakeLists.txt` | one target `_backtest_cpp` and its compiler flags |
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
- **The fix:** `python_pow` in `backtest.cpp` copies CPython's rule. For a finite, non-zero base:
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
  Python `Result` 字段相同的 dict。**尚未测量性能**（那是 C3），这里不做任何速度结论。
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
- **Speed:** not measured yet (C3).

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
