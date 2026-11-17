// Python bindings for the C++ backtester: module analytics_cpp._backtest_cpp,
// one function backtest(open, close, short, long, cost_bps=0.0, start=None).
//
// Only conversions live here (NumPy <-> C++); every rule is in backtest.cpp.
#include <pybind11/pybind11.h>
#include <pybind11/numpy.h>
#include <pybind11/stl.h>   // std::optional<int> <-> None / int

#include <climits>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

#include <thread>

#include "backtest.hpp"
#include "sweep.hpp"

namespace py = pybind11;

// c_style | forcecast: a 1-D contiguous float64 array is passed WITHOUT a copy
// (C++ reads NumPy's own buffer); anything else (a list, an int array, a strided
// column like close[:, j]) is first converted by pybind11 into a new float64 array.
using PriceArray = py::array_t<double, py::array::c_style | py::array::forcecast>;

// Length of a 1-D price array as an int (the core uses int indexes).
static int length_of(const PriceArray& a, const std::string& name) {
    if (a.ndim() != 1) {
        throw std::invalid_argument(name + " must be 1-D");   // -> ValueError
    }
    if (a.shape(0) > INT_MAX) {
        throw std::invalid_argument(name + " is too long");
    }
    return static_cast<int>(a.shape(0));
}

// std::vector<double> -> new float64 NumPy array (this constructor copies the data).
static py::array_t<double> doubles_to_numpy(const std::vector<double>& v) {
    return py::array_t<double>(static_cast<py::ssize_t>(v.size()), v.data());
}

// std::vector<int> -> new int64 NumPy array (the dtype Python's np.array(list of int) has).
static py::array_t<std::int64_t> ints_to_numpy(const std::vector<int>& v) {
    py::array_t<std::int64_t> out(static_cast<py::ssize_t>(v.size()));
    std::int64_t* data = out.mutable_data();
    for (std::size_t i = 0; i < v.size(); ++i) {
        data[i] = v[i];
    }
    return out;
}

// Metrics -> dict with the same keys as Python's compute_metrics.
static py::dict metrics_to_dict(const Metrics& m) {
    py::dict d;
    d["total_return"] = m.total_return;
    d["annualized"] = m.annualized;
    d["sharpe"] = m.sharpe;
    d["max_drawdown"] = m.max_drawdown;
    d["trades"] = m.trades;
    d["n_days"] = m.n_days;
    return d;
}

// The Python-facing function. pybind11 converts the arguments before this runs:
// a float for short/long/start is rejected with TypeError (like operator.index).
static py::dict backtest_py(PriceArray open, PriceArray close, int short_win, int long_win,
                            double cost_bps, std::optional<int> start) {
    const int n_open = length_of(open, "open");
    const int n_close = length_of(close, "close");
    const int t0 = start.has_value() ? start.value() : long_win;   // None -> long

    // std::invalid_argument / domain_error -> ValueError, overflow_error -> OverflowError.
    const Result res = backtest(open.data(), n_open, close.data(), n_close,
                                short_win, long_win, cost_bps, t0);

    py::dict out;
    out["sma_short"] = doubles_to_numpy(res.sma_short);
    out["sma_long"] = doubles_to_numpy(res.sma_long);
    out["signal"] = ints_to_numpy(res.signal);
    out["position"] = ints_to_numpy(res.position);
    out["daily_ret"] = doubles_to_numpy(res.daily_ret);
    out["equity"] = doubles_to_numpy(res.equity);
    out["t0"] = res.t0;
    out["metrics"] = metrics_to_dict(res.metrics);
    out["bh_metrics"] = metrics_to_dict(res.bh_metrics);
    return out;
}

// --- C3: the sweep ------------------------------------------------------------

// Threads the machine can run at once (std::thread::hardware_concurrency); 1 if unknown.
static int hardware_threads() {
    const unsigned n = std::thread::hardware_concurrency();
    return n == 0 ? 1 : static_cast<int>(n);
}

// A row-major vector of rows * cols values -> new [rows, cols] NumPy array (copied).
static py::array_t<double> doubles_to_numpy_2d(const std::vector<double>& v, int rows, int cols) {
    py::array_t<double> out({static_cast<py::ssize_t>(rows), static_cast<py::ssize_t>(cols)});
    double* data = out.mutable_data();
    for (std::size_t i = 0; i < v.size(); ++i) {
        data[i] = v[i];
    }
    return out;
}

static py::array_t<std::int64_t> ints_to_numpy_2d(const std::vector<int>& v, int rows, int cols) {
    py::array_t<std::int64_t> out({static_cast<py::ssize_t>(rows), static_cast<py::ssize_t>(cols)});
    std::int64_t* data = out.mutable_data();
    for (std::size_t i = 0; i < v.size(); ++i) {
        data[i] = v[i];
    }
    return out;
}

// sweep(open[T, N], close[T, N], shorts[P], longs[P], start, cost_bps, n_threads).
// shorts / longs are the per-pair arrays from sweep_grid. pybind11 converts them to
// std::vector<int> (a float is a TypeError, like operator.index). A C-contiguous float64
// [T, N] array is read without a copy; anything else is converted first (c_style | forcecast).
static py::dict sweep_py(PriceArray open, PriceArray close, std::vector<int> shorts,
                         std::vector<int> longs, int start, double cost_bps,
                         std::optional<int> n_threads) {
    // Shape checks: the same order and messages as sweep_ref.check_shapes.
    if (open.ndim() != 2 || close.ndim() != 2) {
        throw std::invalid_argument("open and close must be 2-D [T, N]");
    }
    if (open.shape(0) != close.shape(0) || open.shape(1) != close.shape(1)) {
        throw std::invalid_argument("open and close must have the same shape");
    }
    if (close.shape(1) < 1) {
        throw std::invalid_argument("need at least one stock");
    }
    if (shorts.size() != longs.size()) {
        throw std::invalid_argument("pair_short and pair_long must have the same length");
    }
    if (shorts.empty()) {
        throw std::invalid_argument("need at least one pair");
    }
    if (close.shape(0) > INT_MAX || close.shape(1) > INT_MAX ||
        static_cast<double>(close.shape(1)) * static_cast<double>(shorts.size()) > INT_MAX) {
        throw std::invalid_argument("input is too large");
    }
    const int T = static_cast<int>(close.shape(0));
    const int N = static_cast<int>(close.shape(1));
    const int P = static_cast<int>(shorts.size());

    // None or 0 = all hardware threads.
    int threads = n_threads.has_value() ? n_threads.value() : 0;
    if (threads < 0) {
        throw std::invalid_argument("n_threads must be >= 0 (0 or None = all hardware threads)");
    }
    if (threads == 0) {
        threads = hardware_threads();
    }

    const double* open_ptr = open.data();
    const double* close_ptr = close.data();
    SweepOutput res;
    {
        // Release the GIL while C++ computes: the core uses no Python objects, only these
        // pointers and C++ vectors. `open` / `close` keep their arrays alive until this
        // function returns. The caller must not change the arrays from another Python
        // thread during the call. The GIL is taken back at the closing brace, also when
        // sweep() throws.
        py::gil_scoped_release release;
        res = sweep(open_ptr, close_ptr, T, N, shorts, longs, start, cost_bps, threads);
    }

    // The same keys, order and dtypes as sweep_ref.sweep.
    py::dict out;
    out["total_return"] = doubles_to_numpy_2d(res.total_return, N, P);
    out["annualized"] = doubles_to_numpy_2d(res.annualized, N, P);
    out["sharpe"] = doubles_to_numpy_2d(res.sharpe, N, P);
    out["max_drawdown"] = doubles_to_numpy_2d(res.max_drawdown, N, P);
    out["trades"] = ints_to_numpy_2d(res.trades, N, P);
    out["n_days"] = ints_to_numpy_2d(res.n_days, N, P);
    return out;
}

// sma_signal_days(close[T], windows, start) -> [n_windows, T - start]: the SMAs the sweep
// uses (days start-1 .. T-2), exposed so the tests can compare them with backtest_ref.sma.
static py::array_t<double> sma_signal_days_py(PriceArray close, std::vector<int> windows, int start) {
    const int T = length_of(close, "close");
    const std::vector<double> sma = sma_signal_days(close.data(), T, windows, start);
    return doubles_to_numpy_2d(sma, static_cast<int>(windows.size()), T - start);
}

// PYBIND11_MODULE(name, m): `name` must equal the target name in CMakeLists.txt.
PYBIND11_MODULE(_backtest_cpp, m) {
    m.doc() = "C++ SMA crossover backtester (C2) and parameter sweep (C3), bitwise copies "
              "of backtest_ref.py and sweep_ref.py";
    m.def("backtest", &backtest_py,
          py::arg("open"), py::arg("close"), py::arg("short"), py::arg("long"),
          py::arg("cost_bps") = 0.0, py::arg("start") = py::none(),
          "Same as analytics_cpp.backtest_ref.backtest; returns a dict of the Result fields.");
    m.def("sweep", &sweep_py,
          py::arg("open"), py::arg("close"), py::arg("shorts"), py::arg("longs"), py::arg("start"),
          py::arg("cost_bps") = 0.0, py::arg("n_threads") = py::none(),
          "Same as analytics_cpp.sweep_ref.sweep, on n_threads threads (None/0 = all).");
    m.def("sma_signal_days", &sma_signal_days_py,
          py::arg("close"), py::arg("windows"), py::arg("start"),
          "SMA of each window on days start-1 .. T-2 (the sweep's SMAs), [n_windows, T - start].");
    m.def("hardware_threads", &hardware_threads,
          "std::thread::hardware_concurrency() (1 if unknown).");
}
