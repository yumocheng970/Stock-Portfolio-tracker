# Builds the pybind11 module analytics_cpp/_backtest_cpp*.so (C2 backtest + C3 sweep).
# From the repo root, conda env spt-cpp:
#   cmake -S analytics_cpp -B analytics_cpp/build -G Ninja -DCMAKE_BUILD_TYPE=Release
#   cmake --build analytics_cpp/build

# CMake 4 rejects minimum versions below 3.5; 3.15 is what pybind11 3.x needs.
cmake_minimum_required(VERSION 3.15)
project(analytics_cpp LANGUAGES CXX)

# Plain ISO C++17: -std=c++17. With extensions ON CMake would pass -std=gnu++17,
# and GCC's GNU mode defaults to -ffp-contract=fast (fuses a*b+c into one FMA).
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Release by default. CMake's own Release flags are "-O3 -DNDEBUG"; we want -O2 only.
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()
set(CMAKE_CXX_FLAGS_RELEASE "-O2")

# No link-time optimization. pybind11 would add -flto=auto, which re-optimizes the code
# at link time; turning it off keeps the build to: compile with the flags below, then link.
set(CMAKE_INTERPROCEDURAL_OPTIMIZATION OFF)

# Find Python with CMake's modern FindPython module (the old FindPythonInterp /
# FindPythonLibs are removed in CMake 4 and print deprecation warnings).
set(PYBIND11_FINDPYTHON ON)

# pybind11 ships a CMake config file inside the conda env (share/cmake/pybind11).
find_package(pybind11 CONFIG REQUIRED)

# std::thread (C3 sweep) needs the platform's thread library (-pthread on Linux).
find_package(Threads REQUIRED)

# Write build/compile_commands.json: the exact compile line of every file
# (bench_sweep.py reads the real flags from it).
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# One Python extension module; the name must match PYBIND11_MODULE(...) in bindings.cpp.
pybind11_add_module(_backtest_cpp src/bindings.cpp src/backtest.cpp src/sweep.cpp)
target_link_libraries(_backtest_cpp PRIVATE Threads::Threads)

# Warnings on. -ffp-contract=off: never fuse multiply + add, so every operation is
# rounded exactly as in Python. Never -ffast-math or -O3.
target_compile_options(_backtest_cpp PRIVATE -Wall -Wextra -Wpedantic -ffp-contract=off)

# Put the .so next to __init__.py so `from analytics_cpp import _backtest_cpp` works.
set_target_properties(_backtest_cpp PROPERTIES
  LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
