// Python bindings for the C++ backtester (module analytics_cpp._backtest_cpp).
//
// Step 1 skeleton: one trivial function that reads a NumPy array, to prove that
// the build, the import and the array path work. Step 2 replaces it with backtest().
#include <pybind11/pybind11.h>
#include <pybind11/numpy.h>

#include <stdexcept>

namespace py = pybind11;

// Sum of a 1-D float64 array, plain loop from index 0 upward.
// c_style | forcecast: a contiguous float64 array is passed without a copy;
// anything else (a list, an int array, a strided slice) is converted into a new
// contiguous float64 array first.
static double sum_values(py::array_t<double, py::array::c_style | py::array::forcecast> values) {
    if (values.ndim() != 1) {
        throw std::invalid_argument("values must be 1-D");   // pybind11 -> ValueError
    }
    const double* data = values.data();                      // read-only view of the buffer
    const py::ssize_t n = values.shape(0);
    double s = 0.0;
    for (py::ssize_t i = 0; i < n; ++i) {
        s = s + data[i];
    }
    return s;
}

// PYBIND11_MODULE(name, m): `name` must equal the target name in CMakeLists.txt.
PYBIND11_MODULE(_backtest_cpp, m) {
    m.doc() = "C++ SMA crossover backtester (C2)";
    m.def("sum_values", &sum_values, py::arg("values"),
          "Step 1 skeleton: plain-loop sum of a 1-D float64 array.");
}
