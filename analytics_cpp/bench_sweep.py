"""C3 benchmark: the four sweep versions on the benchmark grid and the full grid.

Run from the repo root (conda env spt-cpp), after building the C++ module:
    python -m analytics_cpp.bench_sweep                  # full benchmark, writes results/
    python -m analytics_cpp.bench_sweep --batch-shapes   # + NumPy batch-shape comparison
    python -m analytics_cpp.bench_sweep --quick          # bench grid, 1 run, writes nothing

What is timed: ONE call of a sweep function on the already-loaded [T, 25]
open / close arrays, from the call to the returned dict of [25, P] arrays.
That includes the version's own input checks and conversion (tolist,
transpose or column copy), the SMA precompute, every (stock, pair) backtest
and building the output arrays. Not timed: loading the cache, imports, the
warm-up run and the bitwise comparisons.

Per version: 1 untimed warm-up run, then RUNS timed runs (time.perf_counter);
median, min and max are reported. Before any timing, the warm-up result must
be bitwise identical to the reference result (pure Python; for the batch
shapes: sweep_numpy.sweep), and every timed run's result is checked again.
"""
import argparse
import datetime
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from analytics_cpp import prices_cache, sweep_grid, sweep_numpy, sweep_ref
from analytics_cpp.sweep_grid import METRIC_FLOATS, METRIC_INTS, METRICS

HERE = Path(__file__).resolve().parent
RESULTS_DIR = HERE / "results"
FULL_CPP_PATH = HERE / "data" / "sweep_full_cpp.npz"
COMPILE_COMMANDS = HERE / "build" / "compile_commands.json"
RUNS = 5
SCALING_THREADS = (1, 2, 4, 8)          # + all hardware threads
CHUNK_ROWS = (32, 64, 128, 256, 1024, 4096)

TIMED_REGION = ("one sweep call on the loaded [T, 25] arrays: input checks and conversion, "
                "SMA precompute, all (stock, pair) backtests, building the output arrays. "
                "Not timed: cache load, imports, warm-up, bitwise checks.")


def load_cpp():
    """The C++ module; stops with the build command if it is missing or older than src/."""
    try:
        from analytics_cpp import _backtest_cpp
    except ImportError as exc:
        sys.exit(f"C++ module not built ({exc}). Build first:\n"
                 "  cmake -S analytics_cpp -B analytics_cpp/build -G Ninja -DCMAKE_BUILD_TYPE=Release"
                 " && cmake --build analytics_cpp/build")
    built = Path(_backtest_cpp.__file__).stat().st_mtime
    sources = list((HERE / "src").iterdir()) + [HERE / "CMakeLists.txt"]
    stale = [p.name for p in sources if p.stat().st_mtime > built]
    if stale:
        sys.exit(f"C++ module is older than {', '.join(stale)}: rebuild first (cmake --build analytics_cpp/build)")
    return _backtest_cpp


# --- bitwise identity ---------------------------------------------------------

def first_difference(got, want):
    """None if two sweep outputs are identical (keys, dtypes, shapes, 64-bit patterns),
    else a description of the first difference."""
    if list(got) != list(want):
        return f"keys {list(got)} vs {list(want)}"
    for key in METRICS:
        a, b = got[key], want[key]
        if a.dtype != b.dtype or a.shape != b.shape:
            return f"{key}: {a.dtype}{a.shape} vs {b.dtype}{b.shape}"
        if key in METRIC_FLOATS:
            a, b = a.view(np.uint64), b.view(np.uint64)
        differ = np.count_nonzero(a != b)
        if differ:
            return f"{key}: {differ} values differ"
    return None


def require_identical(label, got, want):
    diff = first_difference(got, want)
    if diff is not None:
        raise AssertionError(f"{label}: result differs from the reference ({diff}); no timing reported")


# --- timing ---------------------------------------------------------------------

def time_version(label, fn, runs, reference=None):
    """Warm-up (untimed), identity check, then `runs` timed runs.
    reference None: this version IS the reference; its warm-up result is returned."""
    print(f"  {label}: warm-up ...", end="", flush=True)
    out = fn()
    if reference is not None:
        require_identical(label, out, reference)
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        result = fn()
        times.append(time.perf_counter() - start)
        require_identical(label, result, out)      # every run gives the same bits
    print(f" median {statistics.median(times):.4f} s ({runs} runs)", flush=True)
    return out, {"label": label, "runs_s": times, "median_s": statistics.median(times),
                 "min_s": min(times), "max_s": max(times)}


def run_grid(name, pairs, stocks, cpp, runs, versions, threads_list):
    """Times the versions on one grid.
    Returns (entries, pure-Python result, C++ result of the last thread count)."""
    _, open_, close = stocks
    pair_short, pair_long = pairs
    args = (open_, close, pair_short, pair_long, sweep_grid.START, sweep_grid.COST_BPS)
    print(f"{name} grid: {len(pair_short)} pairs x {close.shape[1]} stocks "
          f"= {len(pair_short) * close.shape[1]} backtests", flush=True)

    entries = []
    reference, entry = time_version("pure Python", lambda: sweep_ref.sweep(*args), runs)
    entries.append(dict(entry, version="pure Python", threads=1))
    if "numpy" in versions:
        _, entry = time_version("NumPy", lambda: sweep_numpy.sweep(*args), runs, reference)
        entries.append(dict(entry, version="NumPy", threads=1))
    cpp_all = None
    for n in threads_list:
        out, entry = time_version(f"C++ {n} thread(s)", lambda: cpp.sweep(*args, n), runs, reference)
        entries.append(dict(entry, version="C++", threads=n))
        cpp_all = out
    for e in entries:
        e.update(grid=name, pairs=len(pair_short), backtests=len(pair_short) * close.shape[1])
    return entries, reference, cpp_all


# --- NumPy batch shapes (the step-2 comparison) ---------------------------------

def numpy_prepare(open_, close, pair_short, pair_long):
    """Everything sweep_numpy.sweep does before its batch loop (same checks)."""
    open_, close, shorts, longs, t0 = sweep_ref.check_shapes(
        open_, close, pair_short, pair_long, sweep_grid.START)
    if not np.all(open_ > 0) or not np.all(close > 0):
        raise ValueError("prices must be positive numbers without NaN")
    sweep_ref.check_windows(shorts, longs, close.shape[0], t0)
    c = sweep_ref.check_cost(sweep_grid.COST_BPS)
    open_t, close_t = np.ascontiguousarray(open_.T), np.ascontiguousarray(close.T)
    smas = sweep_numpy.sma_window_days(close_t, set(shorts) | set(longs), t0)
    returns = sweep_numpy.candidate_returns(open_t, close_t, t0, c)
    return np.array(shorts), np.array(longs), smas, returns, close.shape[0] - t0


def numpy_finish(e_final, sharpe, max_dd, trades, n):
    """The output dict, as at the end of sweep_numpy.sweep."""
    exponent = 252.0 / n
    annualized = np.array([math.pow(e, exponent) - 1.0 for e in e_final.ravel().tolist()],
                          dtype=np.float64).reshape(e_final.shape)
    return {"total_return": e_final - 1.0, "annualized": annualized, "sharpe": sharpe,
            "max_drawdown": max_dd, "trades": trades.astype(np.int64),
            "n_days": np.full(e_final.shape, n, dtype=np.int64)}


def shape_per_long(open_, close, pair_short, pair_long):
    """Per long window, all stocks at once: [k, N, D]."""
    shorts, longs, smas, (er, hr, xr), n = numpy_prepare(open_, close, pair_short, pair_long)
    N, P = close.shape[1], len(shorts)
    res = [np.empty((N, P)) for _ in range(3)] + [np.empty((N, P), dtype=np.int64)]
    with np.errstate(over="ignore", invalid="ignore"):
        for long in sorted(set(longs.tolist())):
            cols = np.flatnonzero(longs == long)
            sig = np.stack([smas[s] for s in shorts[cols].tolist()]) > smas[long]
            for arr, value in zip(res, sweep_numpy.batch_metrics(sig, er, hr, xr)):
                arr[:, cols] = value.T
    return numpy_finish(*res, n)


def shape_chunks(rows):
    """Fixed chunks of `rows` (pair, stock) items, gathered into [rows, D] arrays."""
    def run(open_, close, pair_short, pair_long):
        shorts, longs, smas, (er, hr, xr), n = numpy_prepare(open_, close, pair_short, pair_long)
        N, P = close.shape[1], len(shorts)
        windows = sorted(smas)
        row_of = {w: i for i, w in enumerate(windows)}
        sma3 = np.stack([smas[w] for w in windows])                  # [W, N, D]
        item_pair = np.repeat(np.arange(P), N)                       # item = p * N + j
        item_stock = np.tile(np.arange(N), P)
        w_short = np.array([row_of[s] for s in shorts.tolist()])[item_pair]
        w_long = np.array([row_of[l] for l in longs.tolist()])[item_pair]
        flat = [np.empty(P * N) for _ in range(3)] + [np.empty(P * N, dtype=np.int64)]
        with np.errstate(over="ignore", invalid="ignore"):
            for a in range(0, P * N, rows):
                b = min(a + rows, P * N)
                j = item_stock[a:b]
                sig = sma3[w_short[a:b], j] > sma3[w_long[a:b], j]
                for arr, value in zip(flat, sweep_numpy.batch_metrics(sig, er[j], hr[j], xr[j])):
                    arr[a:b] = value
        return numpy_finish(*[arr.reshape(P, N).T.copy() for arr in flat], n)
    return run


def run_batch_shapes(name, pairs, stocks, runs, reference):
    """reference: the pure-Python result on the same grid."""
    _, open_, close = stocks
    args = (open_, close, *pairs)
    shapes = [("per (stock, long): [k, D] (sweep_numpy.sweep)",
               lambda: sweep_numpy.sweep(*args, sweep_grid.START, sweep_grid.COST_BPS)),
              ("per long, all stocks: [k, N, D]", lambda: shape_per_long(*args))]
    for rows in CHUNK_ROWS:
        shapes.append((f"chunks of {rows} gathered rows: [{rows}, D]",
                       lambda rows=rows: shape_chunks(rows)(*args)))
    print(f"NumPy batch shapes, {name} grid:", flush=True)
    entries = []
    for label, fn in shapes:
        _, entry = time_version(label, fn, runs, reference)
        entries.append(dict(entry, grid=name, shape=label))
    return entries


# --- environment --------------------------------------------------------------

def command_output(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def environment(cpp):
    cpu_model = None
    with open("/proc/cpuinfo") as f:
        for line in f:
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    lscpu = {}
    for line in (command_output(["lscpu"]) or "").splitlines():
        key, _, value = line.partition(":")
        lscpu[key.strip()] = value.strip()
    cores = sockets = None
    if lscpu.get("Core(s) per socket", "").isdigit() and lscpu.get("Socket(s)", "").isdigit():
        cores = int(lscpu["Core(s) per socket"]) * int(lscpu["Socket(s)"])
        sockets = int(lscpu["Socket(s)"])
    proc_version = Path("/proc/version").read_text().strip()

    flags = compiler = None
    if COMPILE_COMMANDS.exists():
        for cmd in json.loads(COMPILE_COMMANDS.read_text()):
            if cmd["file"].endswith("sweep.cpp"):
                parts = cmd["command"].split()
                compiler = parts[0]
                flags = " ".join(p for p in parts[1:] if p.startswith(("-O", "-std", "-f", "-W", "-m")))
    gxx = command_output([compiler, "--version"]).splitlines()[0] if compiler else None

    head = command_output(["git", "-C", str(HERE), "rev-parse", "--short", "HEAD"])
    dirty = command_output(["git", "-C", str(HERE), "status", "--porcelain", "--", "."])
    return {
        "date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "cpu_model": cpu_model,
        "nproc": int(command_output(["nproc"]) or os.cpu_count()),
        "physical_cores": cores,
        "sockets": sockets,
        "threads_per_core": lscpu.get("Thread(s) per core"),
        "cpp_hardware_threads": cpp.hardware_threads(),
        "wsl": "microsoft" in proc_version.lower(),
        "kernel": platform.release(),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "compiler": gxx,
        "compile_flags_sweep_cpp": flags,
        "git_head": head,
        "git_uncommitted_in_analytics_cpp": dirty.splitlines() if dirty else [],
        "timed_region": TIMED_REGION,
        "runs_per_version": None,      # filled in by main
    }


# --- report -------------------------------------------------------------------

def fmt_s(x):
    return f"{x:.3f}" if x >= 0.1 else f"{x:.4f}"


def speedup(base, entry):
    return f"{base['median_s'] / entry['median_s']:.1f}x" if base else "not run"


def grid_table(entries, fastest_shape=None):
    """Timing table. fastest_shape: a batch-shape entry that is faster than
    sweep_numpy.sweep; it gets its own speedup column."""
    numpy_e = next((e for e in entries if e["version"] == "NumPy"), None)
    python_e = next((e for e in entries if e["version"] == "pure Python"), None)
    header = ("| version | threads | median (s) | min (s) | max (s) | speedup vs NumPy (sweep_numpy.sweep) "
              "| speedup vs pure Python |")
    if fastest_shape:
        header += " speedup vs fastest NumPy shape |"
    lines = [header, "|---" * header.count(" |") + "|"]
    for e in entries:
        row = (f"| {e['version']} | {e['threads']} | {fmt_s(e['median_s'])} | {fmt_s(e['min_s'])} | "
               f"{fmt_s(e['max_s'])} | {speedup(numpy_e, e)} | {speedup(python_e, e)} |")
        if fastest_shape:
            row += f" {speedup(fastest_shape, e)} |"
        lines.append(row)
    return lines


def fastest_numpy(shapes):
    """(fastest shape entry or None, note). The rule: speedup vs NumPy is against the
    fastest bitwise-identical NumPy shape measured on the full grid."""
    if not shapes:
        return None, ("NumPy batch shapes were not measured in this run (`--batch-shapes`), so it is "
                      "not checked that sweep_numpy.sweep is the fastest NumPy shape.")
    fastest = min(shapes, key=lambda e: e["median_s"])
    if fastest is shapes[0]:                 # shapes[0] is sweep_numpy.sweep
        return None, ("sweep_numpy.sweep is the fastest bitwise-identical NumPy batch shape measured on "
                      "the full grid, so the NumPy speedups are against the fastest NumPy version.")
    return fastest, (f"**FLAG:** sweep_numpy.sweep is NOT the fastest NumPy batch shape measured on the "
                     f"full grid: `{fastest['shape']}` has median {fmt_s(fastest['median_s'])} s vs "
                     f"{fmt_s(shapes[0]['median_s'])} s (both bitwise identical to pure Python). Both "
                     "speedups are shown; sweep_numpy.py was not changed.")


def write_report(env, bench, full, shapes):
    full_cpp = [e for e in full if e["version"] == "C++"]
    max_t = env["cpp_hardware_threads"]
    main_rows = [e for e in full if e["version"] != "C++" or e["threads"] in (1, max_t)]
    one = next(e for e in full_cpp if e["threads"] == 1)
    fastest_shape, numpy_note = fastest_numpy(shapes)

    lines = ["# C3 sweep benchmark", "",
             f"Generated by `python -m analytics_cpp.bench_sweep` on {env['date']}.",
             "", "## Environment", "",
             "| item | value |", "|---|---|"]
    for key in ("cpu_model", "physical_cores", "threads_per_core", "nproc", "cpp_hardware_threads",
                "wsl", "kernel", "python", "numpy", "compiler", "compile_flags_sweep_cpp", "git_head",
                "git_uncommitted_in_analytics_cpp", "runs_per_version"):
        value = env[key]
        if isinstance(value, list):
            value = ", ".join(value) if value else "none"
        lines.append(f"| {key} | {value} |")
    lines += ["", f"**Timed region:** {TIMED_REGION}",
              f"Each version: 1 untimed warm-up, then {env['runs_per_version']} timed run(s) "
              "(`time.perf_counter`). Before timing, every result was checked bitwise identical to the "
              "pure-Python result on the same grid (all 6 metrics: floats as 64-bit patterns, ints exact).",
              "", f"## Full grid ({full[0]['pairs']} pairs x 25 stocks = {full[0]['backtests']} backtests)",
              "", numpy_note, "", *grid_table(main_rows, fastest_shape),
              "", f"## Thread scaling, C++, full grid (nproc {env['nproc']}, "
              f"{env['physical_cores']} physical cores)", "",
              "| threads | median (s) | min (s) | max (s) | speedup vs 1 thread | speedup / threads |",
              "|---|---|---|---|---|---|"]
    for e in full_cpp:
        s = one["median_s"] / e["median_s"]
        lines.append(f"| {e['threads']} | {fmt_s(e['median_s'])} | {fmt_s(e['min_s'])} | {fmt_s(e['max_s'])} "
                     f"| {s:.2f}x | {s / e['threads']:.2f} |")
    lines += ["", f"## Benchmark grid ({bench[0]['pairs']} pairs x 25 stocks = {bench[0]['backtests']} "
              "backtests, secondary)", "",
              "Speedup vs NumPy here is against sweep_numpy.sweep (batch shapes were measured on the full "
              "grid only).", "", *grid_table(bench), "", "## NumPy batch shapes", ""]
    if shapes:
        lines += [f"Grid: {shapes[0]['grid']}. Every shape was checked bitwise identical to the "
                  "pure-Python result before timing.", "",
                  "| batch shape | median (s) | min (s) | max (s) |", "|---|---|---|---|"]
        lines += [f"| {e['shape']} | {fmt_s(e['median_s'])} | {fmt_s(e['min_s'])} | {fmt_s(e['max_s'])} |"
                  for e in shapes]
    else:
        lines.append("Not run in this benchmark (use `--batch-shapes`).")
    lines += ["", "All times in seconds; speedups are ratios of medians."]

    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / "bench_sweep.md").write_text("\n".join(lines) + "\n")
    (RESULTS_DIR / "bench_sweep.json").write_text(json.dumps(
        {"environment": env, "full_grid": full, "bench_grid": bench, "batch_shapes": shapes,
         "numpy_fastest_shape_full_grid": fastest_shape["shape"] if fastest_shape else
         ("sweep_numpy.sweep" if shapes else None)},
        indent=2) + "\n")


def save_full_cpp(result, tickers, pairs, env):
    """Full-grid C++ results for C4 (git-ignored data/)."""
    FULL_CPP_PATH.parent.mkdir(exist_ok=True)
    np.savez(FULL_CPP_PATH, tickers=tickers, pair_short=pairs[0], pair_long=pairs[1],
             start=sweep_grid.START, cost_bps=sweep_grid.COST_BPS,
             meta_json=np.array(json.dumps({"created_at": env["date"], "git_head": env["git_head"]})),
             **result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true",
                        help="benchmark grid only, 1 timed run, C++ 1 and all threads; writes nothing")
    parser.add_argument("--batch-shapes", action="store_true",
                        help="also time the NumPy batch shapes (full grid; bench grid with --quick)")
    args = parser.parse_args(argv)

    cpp = load_cpp()
    if not prices_cache.DEFAULT_PATH.exists():
        sys.exit("no price cache: run python -m analytics_cpp.build_cache first")
    cache = prices_cache.load()                      # not timed
    stocks = sweep_grid.stock_arrays(cache)
    env = environment(cpp)
    runs = 1 if args.quick else RUNS
    env["runs_per_version"] = runs
    max_t = cpp.hardware_threads()
    print(f"CPU {env['cpu_model']}, nproc {env['nproc']}, physical cores {env['physical_cores']}, "
          f"{runs} timed run(s) per version", flush=True)

    bench, bench_ref, _ = run_grid("benchmark", sweep_grid.bench_pairs(), stocks, cpp, runs,
                                   ("numpy",), sorted({1, max_t}))
    if args.quick:
        if args.batch_shapes:
            run_batch_shapes("benchmark", sweep_grid.bench_pairs(), stocks, runs, bench_ref)
        print("--quick: nothing written")
        return 0

    full_pairs = sweep_grid.full_pairs()
    full, full_ref, cpp_full = run_grid("full", full_pairs, stocks, cpp, runs, ("numpy",),
                                        sorted(set(SCALING_THREADS) | {max_t}))
    shapes = run_batch_shapes("full", full_pairs, stocks, runs, full_ref) if args.batch_shapes else []
    save_full_cpp(cpp_full, stocks[0], full_pairs, env)
    write_report(env, bench, full, shapes)
    print(f"wrote {RESULTS_DIR / 'bench_sweep.md'}, {RESULTS_DIR / 'bench_sweep.json'}, {FULL_CPP_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
