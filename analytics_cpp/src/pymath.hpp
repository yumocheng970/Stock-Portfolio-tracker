// Python's math.pow for C++, shared by backtest.cpp (C2) and sweep.cpp (C3).
// Moved here unchanged from backtest.cpp. `inline` lets two .cpp files include
// the same function definition without a "defined twice" link error.
#pragma once

#include <cmath>
#include <stdexcept>

// Python's math.pow(x, y), for the finite y = 252.0 / N used here.
// std::pow returns NaN or inf where math.pow raises instead (CPython rule:
// finite non-zero x, non-finite result -> NaN = ValueError "math domain error",
// inf = OverflowError "math range error"). pybind11 turns std::domain_error into
// ValueError and std::overflow_error into OverflowError.
inline double python_pow(double x, double y) {
    const double result = std::pow(x, y);
    if (std::isfinite(x) && x != 0.0 && !std::isfinite(result)) {
        if (std::isnan(result)) {
            throw std::domain_error("math domain error");    // negative x, non-integer y
        }
        throw std::overflow_error("math range error");       // result too large
    }
    return result;
}
