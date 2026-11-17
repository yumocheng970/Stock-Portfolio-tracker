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

#include "backtest.hpp"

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

// PYBIND11_MODULE(name, m): `name` must equal the target name in CMakeLists.txt.
PYBIND11_MODULE(_backtest_cpp, m) {
    m.doc() = "C++ SMA crossover backtester (C2), bitwise copy of backtest_ref.py";
    m.def("backtest", &backtest_py,
          py::arg("open"), py::arg("close"), py::arg("short"), py::arg("long"),
          py::arg("cost_bps") = 0.0, py::arg("start") = py::none(),
          "Same as analytics_cpp.backtest_ref.backtest; returns a dict of the Result fields.");
}
