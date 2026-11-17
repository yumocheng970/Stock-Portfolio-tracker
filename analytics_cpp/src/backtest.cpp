// C2 core: line-by-line copy of analytics_cpp/backtest_ref.py.
//
// Rules for bitwise equality with Python (whose floats are IEEE doubles, one
// rounding per operation):
// - plain for loops in the same order; no std::accumulate / std::reduce;
// - every expression keeps Python's left-to-right grouping, e.g.
//   close[t] / open[t] - 1.0 - c  means  ((close[t] / open[t]) - 1.0) - c;
// - built with -ffp-contract=off (no fused multiply-add) and no -ffast-math.
#include "backtest.hpp"

#include <cmath>
#include <limits>
#include <stdexcept>
#include <string>

static const double TRADING_DAYS = 252.0;

// Python: sma(close, w). Undefined days stay NaN; every defined day gets a FRESH sum.
static std::vector<double> sma(const double* close, int T, int w) {
    std::vector<double> out(T, std::numeric_limits<double>::quiet_NaN());
    for (int t = w - 1; t < T; ++t) {
        double s = 0.0;
        for (int k = t - w + 1; k <= t; ++k) {
            s = s + close[k];
        }
        out[t] = s / w;   // w (int) is converted to double exactly, as in Python
    }
    return out;
}

// Python: signals(sma_s, sma_l, long). 1 = long after this close; warm-up stays 0.
static std::vector<int> signals(const std::vector<double>& sma_s,
                                const std::vector<double>& sma_l, int long_win) {
    const int T = static_cast<int>(sma_s.size());
    std::vector<int> sig(T, 0);
    for (int t = long_win - 1; t < T; ++t) {
        if (sma_s[t] > sma_l[t]) {   // strict: equal SMAs mean flat
            sig[t] = 1;
        }
    }
    return sig;
}

// Python: positions(sig). Yesterday's signal is executed at today's open.
static std::vector<int> positions(const std::vector<int>& sig) {
    const int T = static_cast<int>(sig.size());
    std::vector<int> pos(T, 0);
    for (int t = 1; t < T; ++t) {
        pos[t] = sig[t - 1];
    }
    return pos;
}

// Python: window_returns(open_, close, pos, t0, c). Days t0..T-1; the day
// before t0 counts as flat.
static std::vector<double> window_returns(const double* open, const double* close,
                                          const std::vector<int>& pos, int t0, double c) {
    const int T = static_cast<int>(pos.size());
    std::vector<double> r;
    r.reserve(T - t0);
    for (int t = t0; t < T; ++t) {
        const int prev = (t > t0) ? pos[t - 1] : 0;
        const int now = pos[t];
        if (prev == 0 && now == 1) {          // entry at the open, marked at the close
            r.push_back(close[t] / open[t] - 1.0 - c);
        } else if (prev == 1 && now == 1) {   // hold
            r.push_back(close[t] / close[t - 1] - 1.0);
        } else if (prev == 1 && now == 0) {   // exit at the open
            r.push_back(open[t] / close[t - 1] - 1.0 - c);
        } else {                              // flat
            r.push_back(0.0);
        }
    }
    return r;
}

// Python: equity_curve(r). Equity at each close, starting from 1.0.
static std::vector<double> equity_curve(const std::vector<double>& r) {
    double e = 1.0;
    std::vector<double> curve;
    curve.reserve(r.size());
    for (double x : r) {
        e = e * (1.0 + x);
        curve.push_back(e);
    }
    return curve;
}

// Python's math.pow(x, y), for the finite y = 252.0 / N used here.
// std::pow returns NaN or inf where math.pow raises instead (CPython rule:
// finite non-zero x, non-finite result -> NaN = ValueError "math domain error",
// inf = OverflowError "math range error"). pybind11 turns std::domain_error into
// ValueError and std::overflow_error into OverflowError.
static double python_pow(double x, double y) {
    const double result = std::pow(x, y);
    if (std::isfinite(x) && x != 0.0 && !std::isfinite(result)) {
        if (std::isnan(result)) {
            throw std::domain_error("math domain error");    // negative x, non-integer y
        }
        throw std::overflow_error("math range error");       // result too large
    }
    return result;
}

// Python: compute_metrics(r, equity, trades).
static Metrics compute_metrics(const std::vector<double>& r,
                               const std::vector<double>& equity, int trades) {
    const int n = static_cast<int>(r.size());
    const double e_final = equity.back();

    double sharpe;
    if (n < 2) {
        sharpe = 0.0;
    } else {
        double s = 0.0;
        for (double x : r) {
            s = s + x;
        }
        const double mean = s / n;
        double ss = 0.0;
        for (double x : r) {
            ss = ss + (x - mean) * (x - mean);   // no FMA: -ffp-contract=off
        }
        const double std_dev = std::sqrt(ss / (n - 1));
        sharpe = (std_dev == 0.0) ? 0.0 : mean / std_dev * std::sqrt(TRADING_DAYS);
    }

    double peak = 1.0;                           // the starting capital counts as a peak
    double max_dd = 0.0;
    for (double e : equity) {
        if (e > peak) {
            peak = e;
        }
        const double dd = 1.0 - e / peak;
        if (dd > max_dd) {
            max_dd = dd;
        }
    }

    Metrics m;
    m.total_return = e_final - 1.0;
    m.annualized = python_pow(e_final, TRADING_DAYS / n) - 1.0;
    m.sharpe = sharpe;
    m.max_drawdown = max_dd;
    m.trades = trades;
    m.n_days = n;
    return m;
}

// Python: count_entries(pos, t0). Entries (0 -> 1) inside the window.
static int count_entries(const std::vector<int>& pos, int t0) {
    const int T = static_cast<int>(pos.size());
    int trades = 0;
    for (int t = t0; t < T; ++t) {
        const int prev = (t > t0) ? pos[t - 1] : 0;
        if (prev == 0 && pos[t] == 1) {
            trades += 1;
        }
    }
    return trades;
}

// Python: _check_prices(name, values). !(x > 0) is also true for NaN.
static void check_prices(const std::string& name, const double* values, int n) {
    for (int i = 0; i < n; ++i) {
        if (!(values[i] > 0)) {
            throw std::invalid_argument(name + " must be positive numbers without NaN");
        }
    }
}

// Python: backtest(open_, close, short, long, cost_bps, start). Same checks, same order.
Result backtest(const double* open, int n_open, const double* close, int n_close,
                int short_win, int long_win, double cost_bps, int start) {
    check_prices("open", open, n_open);
    check_prices("close", close, n_close);
    const int T = n_close;
    if (n_open != T) {
        throw std::invalid_argument("open and close must have the same length");
    }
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
    const int t0 = start;
    if (t0 < long_win) {
        throw std::invalid_argument("start must be >= long (" + std::to_string(long_win) + ")");
    }
    if (t0 > T - 1) {
        throw std::invalid_argument("start must be <= T - 1 (" + std::to_string(T - 1) + ")");
    }
    if (!(cost_bps >= 0)) {   // also catches NaN
        throw std::invalid_argument("cost_bps must be >= 0");
    }
    const double c = cost_bps / 10000.0;

    Result res;
    res.sma_short = sma(close, T, short_win);
    res.sma_long = sma(close, T, long_win);
    res.signal = signals(res.sma_short, res.sma_long, long_win);
    res.position = positions(res.signal);
    res.t0 = t0;

    res.daily_ret = window_returns(open, close, res.position, t0, c);
    res.equity = equity_curve(res.daily_ret);
    res.metrics = compute_metrics(res.daily_ret, res.equity, count_entries(res.position, t0));

    const std::vector<int> bh_pos(T, 1);   // always long; entry at open[t0]
    const std::vector<double> bh_r = window_returns(open, close, bh_pos, t0, c);
    res.bh_metrics = compute_metrics(bh_r, equity_curve(bh_r), count_entries(bh_pos, t0));
    return res;
}
