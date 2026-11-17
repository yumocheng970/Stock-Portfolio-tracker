// C3: C++ parameter sweep, bit for bit equal to analytics_cpp/sweep_ref.py.
//
// Pure C++: no pybind11, no Python. For every stock the SMA of each needed
// window is computed ONCE (shared-prefix fresh sums), then every
// (short, long) pair is scored with C1's rules in one metrics-only loop.
// Work is split over n_threads std::threads; each (stock, pair) result is
// written by exactly one thread, so the result does not depend on n_threads.
#pragma once

#include <vector>

// Strategy metrics of every (stock, pair). Every vector has n_stocks * n_pairs
// values, stored row by row: value of (stock j, pair p) is at [j * n_pairs + p],
// the same layout as the [N, P] NumPy arrays of sweep_ref.
struct SweepOutput {
    int n_stocks;
    int n_pairs;
    std::vector<double> total_return;   // E_final - 1.0
    std::vector<double> annualized;     // pow(E_final, 252.0 / N) - 1.0
    std::vector<double> sharpe;         // mean / std(ddof = 1) * sqrt(252.0); 0.0 if N < 2 or std == 0.0
    std::vector<double> max_drawdown;   // largest 1.0 - E / peak, peak starts at 1.0
    std::vector<int> trades;            // 0 -> 1 entries inside the window
    std::vector<int> n_days;            // N = T - start
};

// SMA of each window on the signal days start-1 .. T-2 (the only days whose
// signal becomes a position inside the window), D = T - start values per window.
// Returns n_windows * D values: window windows[i] on day start-1+d is at [i * D + d].
// Same bits as backtest_ref.sma(close, w)[start-1 : T-1].
// Throws std::invalid_argument unless every window is in 1 .. start and start <= T - 1.
std::vector<double> sma_signal_days(const double* close, int T, const std::vector<int>& windows,
                                    int start);

// The sweep. open / close point to T * N prices in row-major [T, N] order
// (price of stock j on day t at [t * N + j]); read only, never stored.
// pair_short[p], pair_long[p] = pair p (from sweep_grid.py).
// Same checks, order and messages as sweep_ref (std::invalid_argument), and
// python_pow's std::domain_error / std::overflow_error for annualized.
// n_threads must be >= 1.
SweepOutput sweep(const double* open, const double* close, int T, int N,
                  const std::vector<int>& pair_short, const std::vector<int>& pair_long,
                  int start, double cost_bps, int n_threads);
