// C2: C++17 copy of the C1 reference backtester (analytics_cpp/backtest_ref.py).
//
// Pure C++: no pybind11, no Python. Every function in backtest.cpp has the
// same name, the same loops and the same operation order as its Python twin,
// so the results are bitwise equal (see README "Exact spec").
#pragma once

#include <vector>

// Strategy or buy-and-hold metrics over the N window returns (Python: the metrics dict).
struct Metrics {
    double total_return;   // E_final - 1.0
    double annualized;     // pow(E_final, 252.0 / N) - 1.0
    double sharpe;         // mean / std(ddof = 1) * sqrt(252.0); 0.0 if N < 2 or std == 0.0
    double max_drawdown;   // largest 1.0 - E / peak, peak starts at 1.0
    int trades;            // 0 -> 1 entries inside the window
    int n_days;            // N = T - t0
};

// Same fields as the Python Result dataclass.
struct Result {
    std::vector<double> sma_short;   // [T], quiet NaN during warm-up
    std::vector<double> sma_long;    // [T], quiet NaN during warm-up
    std::vector<int> signal;         // [T] 0/1, decided at each close
    std::vector<int> position;       // [T] 0/1, held during each day
    std::vector<double> daily_ret;   // [N] strategy returns, window days t0..T-1
    std::vector<double> equity;      // [N] equity at each window close (start 1.0)
    int t0;                          // first window day
    Metrics metrics;                 // strategy
    Metrics bh_metrics;              // buy-and-hold over the same window
};

// Runs the crossover strategy and buy-and-hold over days start..T-1.
// open/close point to n_open / n_close prices (read only, never stored).
// `short` and `long` are C++ keywords, hence short_win / long_win.
// start is required here; the Python binding passes long_win when start is None.
// Throws std::invalid_argument for the same inputs as Python's ValueError, and
// std::domain_error / std::overflow_error where Python's math.pow raises
// ValueError / OverflowError.
Result backtest(const double* open, int n_open, const double* close, int n_close,
                int short_win, int long_win, double cost_bps, int start);
