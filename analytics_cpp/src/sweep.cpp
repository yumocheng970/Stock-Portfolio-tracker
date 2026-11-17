// C3 core: the parameter sweep, a C++ copy of analytics_cpp/sweep_ref.py.
//
// Same rules for bitwise equality as backtest.cpp (C2):
// - plain for loops in C1's order; no std::accumulate / std::reduce;
// - every expression keeps Python's left-to-right grouping;
// - built with -ffp-contract=off (no fused multiply-add) and no -ffast-math.
//
// Two phases, each run by n threads (std::thread) and joined before the next:
//   1. per stock: copy its column, precompute the three candidate returns
//      (they do not depend on the pair) and the SMA of every needed window;
//   2. per (stock, pair) item: one metrics-only loop over the window days.
// Every item writes only its own output slots, so no locks are needed and
// the result is the same for any number of threads.
#include "sweep.hpp"
#include "pymath.hpp"   // python_pow

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <exception>
#include <stdexcept>
#include <string>
#include <thread>

static const double TRADING_DAYS = 252.0;

// Python: sweep_ref.sma_shared / sweep_numpy.sma_window_days.
// s[a] = close[a] + close[a+1] + ... + close[a+L-1], added in increasing order,
// exactly the additions backtest_ref.sma does for window L ending at day a+L-1.
// So one pass L = 1 .. max window gives every window's fresh sum.
std::vector<double> sma_signal_days(const double* close, int T, const std::vector<int>& windows,
                                    int start) {
    if (start > T - 1) {
        throw std::invalid_argument("start must be <= T - 1 (" + std::to_string(T - 1) + ")");
    }
    int max_w = 0;
    for (int w : windows) {
        if (w < 1 || w > start) {
            throw std::invalid_argument("every window must be in 1 .. start");
        }
        max_w = std::max(max_w, w);
    }
    // row_of[L] = output row of window L, or -1 if L is not wanted.
    std::vector<int> row_of(max_w + 1, -1);
    for (std::size_t i = 0; i < windows.size(); ++i) {
        if (row_of[windows[i]] != -1) {
            throw std::invalid_argument("windows must be unique");
        }
        row_of[windows[i]] = static_cast<int>(i);
    }

    const int D = T - start;   // signal days start-1 .. T-2
    std::vector<double> out(windows.size() * static_cast<std::size_t>(D));
    std::vector<double> s(T, 0.0);
    for (int L = 1; L <= max_w; ++L) {
        const int M = T - L + 1;              // starts a = 0 .. T-L have L prices
        for (int a = 0; a < M; ++a) {
            s[a] = s[a] + close[a + L - 1];   // one more price for every start a
        }
        if (row_of[L] >= 0) {
            double* row = &out[static_cast<std::size_t>(row_of[L]) * D];
            for (int d = 0; d < D; ++d) {
                // day t = start-1+d; its window starts at a = t-L+1 = start-L+d
                row[d] = s[start - L + d] / L;   // L (int) converts to double exactly, as in Python
            }
        }
    }
    return out;
}

// Phase 1 result for one stock. D = number of window days.
struct StockData {
    std::vector<double> entry_r;   // [D] 0 -> 1: close[t] / open[t] - 1.0 - c
    std::vector<double> hold_r;    // [D] 1 -> 1: close[t] / close[t-1] - 1.0
    std::vector<double> exit_r;    // [D] 1 -> 0: open[t] / close[t-1] - 1.0 - c
    std::vector<double> sma;       // [n_windows * D] from sma_signal_days
};

// Phase 1 for stock j. The prices of stock j are a strided column of the
// row-major [T, N] input, so they are first copied into contiguous vectors.
static StockData prepare_stock(const double* open, const double* close, int T, int N, int j,
                               int start, double c, const std::vector<int>& windows) {
    std::vector<double> col_open(T);
    std::vector<double> col_close(T);
    for (int t = 0; t < T; ++t) {
        const std::size_t at = static_cast<std::size_t>(t) * N + j;
        col_open[t] = open[at];
        col_close[t] = close[at];
    }

    const int D = T - start;
    StockData sd;
    sd.entry_r.resize(D);
    sd.hold_r.resize(D);
    sd.exit_r.resize(D);
    for (int d = 0; d < D; ++d) {
        const int t = start + d;   // window day
        sd.entry_r[d] = col_close[t] / col_open[t] - 1.0 - c;
        sd.hold_r[d] = col_close[t] / col_close[t - 1] - 1.0;
        sd.exit_r[d] = col_open[t] / col_close[t - 1] - 1.0 - c;
    }
    sd.sma = sma_signal_days(col_close.data(), T, windows, start);
    return sd;
}

// Phase 2 for one (stock, pair) item: C1's signals, positions, window_returns,
// equity_curve, count_entries and compute_metrics in ONE loop over the window
// days, without building those arrays. r is a scratch buffer of D doubles owned
// by the calling thread (it is needed for the variance, which uses the mean).
static void score_pair(const StockData& sd, int row_short, int row_long, int D, double* r,
                       SweepOutput& out, std::size_t item) {
    const double* sma_s = &sd.sma[static_cast<std::size_t>(row_short) * D];
    const double* sma_l = &sd.sma[static_cast<std::size_t>(row_long) * D];

    int prev = 0;          // the day before the window counts as flat
    int trades = 0;
    double e = 1.0;        // equity at the open of the first window day
    double s = 0.0;        // sum of the returns (for the mean)
    double peak = 1.0;     // the starting capital counts as a peak
    double max_dd = 0.0;
    for (int d = 0; d < D; ++d) {
        // Signal at the close of day start-1+d = position held on window day start+d.
        // (C1's "t >= long - 1" always holds here, because start >= long.)
        const int now = (sma_s[d] > sma_l[d]) ? 1 : 0;   // strict: equal SMAs mean flat
        double x;
        if (prev == 0 && now == 1) {          // entry at the open, marked at the close
            x = sd.entry_r[d];
            trades += 1;
        } else if (prev == 1 && now == 1) {   // hold
            x = sd.hold_r[d];
        } else if (prev == 1 && now == 0) {   // exit at the open
            x = sd.exit_r[d];
        } else {                              // flat
            x = 0.0;
        }
        r[d] = x;
        e = e * (1.0 + x);
        s = s + x;
        if (e > peak) {
            peak = e;
        }
        const double dd = 1.0 - e / peak;
        if (dd > max_dd) {
            max_dd = dd;
        }
        prev = now;
    }

    double sharpe;
    if (D < 2) {
        sharpe = 0.0;
    } else {
        const double mean = s / D;
        double ss = 0.0;
        for (int d = 0; d < D; ++d) {
            ss = ss + (r[d] - mean) * (r[d] - mean);   // no FMA: -ffp-contract=off
        }
        const double std_dev = std::sqrt(ss / (D - 1));
        sharpe = (std_dev == 0.0) ? 0.0 : mean / std_dev * std::sqrt(TRADING_DAYS);
    }

    out.total_return[item] = e - 1.0;
    out.annualized[item] = python_pow(e, TRADING_DAYS / D) - 1.0;   // may throw, like math.pow
    out.sharpe[item] = sharpe;
    out.max_drawdown[item] = max_dd;
    out.trades[item] = trades;
    out.n_days[item] = D;
}

// sweep_ref's checks after the shape checks (those are in the binding):
// prices (open, then close), then every pair in grid order, then the cost.
static void check_inputs(const double* open, const double* close, int T, int N,
                         const std::vector<int>& pair_short, const std::vector<int>& pair_long,
                         int start, double cost_bps, int n_threads) {
    // The binding checks these first (same order as sweep_ref); repeated here so the
    // core is safe on its own (an empty grid would make windows.back() invalid).
    if (N < 1) {
        throw std::invalid_argument("need at least one stock");
    }
    if (pair_short.empty() || pair_long.empty()) {
        throw std::invalid_argument("need at least one pair");
    }
    const std::size_t n_prices = static_cast<std::size_t>(T) * N;
    for (std::size_t i = 0; i < n_prices; ++i) {
        if (!(open[i] > 0)) {   // also true for NaN
            throw std::invalid_argument("open must be positive numbers without NaN");
        }
    }
    for (std::size_t i = 0; i < n_prices; ++i) {
        if (!(close[i] > 0)) {
            throw std::invalid_argument("close must be positive numbers without NaN");
        }
    }
    if (pair_short.size() != pair_long.size()) {
        throw std::invalid_argument("pair_short and pair_long must have the same length");
    }
    for (std::size_t p = 0; p < pair_short.size(); ++p) {
        const int short_win = pair_short[p];
        const int long_win = pair_long[p];
        if (short_win < 1) {
            throw std::invalid_argument("short must be >= 1");
        }
        if (short_win >= long_win) {
            throw std::invalid_argument("short must be < long");
        }
        if (T - 1 < long_win) {   // T < long + 1, written so that long + 1 cannot overflow
            throw std::invalid_argument("need at least long + 1 = " +
                                        std::to_string(static_cast<long long>(long_win) + 1) +
                                        " days, got " + std::to_string(T));
        }
        if (start < long_win) {
            throw std::invalid_argument("start must be >= long (" + std::to_string(long_win) + ")");
        }
        if (start > T - 1) {
            throw std::invalid_argument("start must be <= T - 1 (" + std::to_string(T - 1) + ")");
        }
    }
    if (!(cost_bps >= 0)) {   // also catches NaN
        throw std::invalid_argument("cost_bps must be >= 0");
    }
    if (n_threads < 1) {
        throw std::invalid_argument("n_threads must be >= 1");
    }
}

SweepOutput sweep(const double* open, const double* close, int T, int N,
                  const std::vector<int>& pair_short, const std::vector<int>& pair_long,
                  int start, double cost_bps, int n_threads) {
    check_inputs(open, close, T, N, pair_short, pair_long, start, cost_bps, n_threads);
    const double c = cost_bps / 10000.0;
    const int P = static_cast<int>(pair_short.size());
    const int D = T - start;

    // The needed windows, sorted and unique, and the SMA row of each window length.
    std::vector<int> windows(pair_short);
    windows.insert(windows.end(), pair_long.begin(), pair_long.end());
    std::sort(windows.begin(), windows.end());
    windows.erase(std::unique(windows.begin(), windows.end()), windows.end());
    std::vector<int> row_of(windows.back() + 1, -1);
    for (std::size_t i = 0; i < windows.size(); ++i) {
        row_of[windows[i]] = static_cast<int>(i);
    }

    const std::size_t total = static_cast<std::size_t>(N) * P;   // number of (stock, pair) items
    SweepOutput out;
    out.n_stocks = N;
    out.n_pairs = P;
    out.total_return.resize(total);
    out.annualized.resize(total);
    out.sharpe.resize(total);
    out.max_drawdown.resize(total);
    out.trades.resize(total);
    out.n_days.resize(total);

    // A thread must not let an exception escape (that would end the program), so each
    // thread catches it into an exception_ptr; the main thread rethrows it after join().

    // --- Phase 1: per stock. Thread k prepares stocks k, k + n1, k + 2*n1, ...
    // This phase is small (about max_window * T additions per stock), so an uneven
    // split (25 stocks over 16 threads) costs little.
    std::vector<StockData> stocks(N);
    const int n1 = std::min(n_threads, N);
    std::vector<std::exception_ptr> errors1(n1);
    std::vector<std::thread> threads;
    for (int k = 0; k < n1; ++k) {
        // [&, k]: the lambda uses the variables above by reference (no copies) and its
        // own copy of k. Each thread writes only stocks[j] for its own j.
        threads.emplace_back([&, k]() {
            try {
                for (int j = k; j < N; j += n1) {
                    stocks[j] = prepare_stock(open, close, T, N, j, start, c, windows);
                }
            } catch (...) {
                errors1[k] = std::current_exception();
            }
        });
    }
    for (std::thread& th : threads) {
        th.join();   // wait until the thread has finished
    }
    for (const std::exception_ptr& error : errors1) {
        if (error) {
            std::rethrow_exception(error);
        }
    }

    // --- Phase 2: per (stock, pair) item, item = j * P + p (the output index).
    // Thread k takes the contiguous range [total * k / n2, total * (k + 1) / n2).
    // Every item costs about the same (D days, the same work per day), so equal-sized
    // ranges keep the threads equally busy.
    const int n2 = static_cast<int>(std::min<std::size_t>(n_threads, total));
    std::vector<std::exception_ptr> errors2(n2);
    threads.clear();
    for (int k = 0; k < n2; ++k) {
        const std::size_t begin = total * k / n2;
        const std::size_t end = total * (k + 1) / n2;
        threads.emplace_back([&, k, begin, end]() {
            std::vector<double> r(D);   // scratch buffer: allocated once per thread, not per pair
            try {
                for (std::size_t item = begin; item < end; ++item) {
                    const int j = static_cast<int>(item / P);
                    const int p = static_cast<int>(item % P);
                    score_pair(stocks[j], row_of[pair_short[p]], row_of[pair_long[p]], D,
                               r.data(), out, item);
                }
            } catch (...) {
                errors2[k] = std::current_exception();   // this thread stops at its first error
            }
        });
    }
    for (std::thread& th : threads) {
        th.join();
    }
    // Rethrow the error of the smallest failing item: the one a single thread (and
    // sweep_ref, which runs the items in this order) would raise first. Each thread
    // stops at its own first error, and the ranges are in increasing order, so that is
    // the error of the first thread (lowest k) that has one.
    for (int k = 0; k < n2; ++k) {
        if (errors2[k]) {
            std::rethrow_exception(errors2[k]);
        }
    }
    return out;
}
