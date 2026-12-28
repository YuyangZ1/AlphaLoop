cmake_minimum_required(VERSION 3.20)
project(alphaloop_engine LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

option(ALPHALOOP_BUILD_TESTS "Build unit tests" ON)
option(ALPHALOOP_SANITIZE "Build with AddressSanitizer and UBSan" OFF)
option(ALPHALOOP_TSAN "Build with ThreadSanitizer (not with ALPHALOOP_SANITIZE)" OFF)
option(ALPHALOOP_WERROR "Treat warnings in engine and benchmark code as errors" OFF)

if(ALPHALOOP_SANITIZE AND ALPHALOOP_TSAN)
  message(FATAL_ERROR "ThreadSanitizer cannot be combined with AddressSanitizer")
endif()

if(ALPHALOOP_SANITIZE)
  # -fno-sanitize-recover makes any undefined behaviour abort the test run
  # instead of printing a report and continuing.
  add_compile_options(-fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer)
  add_link_options(-fsanitize=address,undefined -fno-sanitize-recover=all)
endif()

if(ALPHALOOP_TSAN)
  # Data races between the replay's threads (itch_sharded.hpp); any report
  # fails the test run (TSAN_OPTIONS=halt_on_error=1 in CI).
  add_compile_options(-fsanitize=thread -fno-omit-frame-pointer)
  add_link_options(-fsanitize=thread)
endif()

set(ALPHALOOP_WARNINGS -Wall -Wextra -Wpedantic)
if(ALPHALOOP_WERROR)
  list(APPEND ALPHALOOP_WARNINGS -Werror)
endif()

# ---- Engine library -------------------------------------------------------
add_library(alphaloop_engine
  src/order_book.cpp
  src/map_order_book.cpp
  src/backtest.cpp
)
target_include_directories(alphaloop_engine PUBLIC include)

# The backtest kernel reproduces numpy's arithmetic, operation by operation.
# Fusing a multiply and an add into one FMA instruction (Clang's default on
# arm64) rounds once instead of twice and changes the last bit.
set_source_files_properties(src/backtest.cpp PROPERTIES COMPILE_OPTIONS "-ffp-contract=off")
target_compile_options(alphaloop_engine PRIVATE ${ALPHALOOP_WARNINGS})

# ---- ITCH reader --------------------------------------------------------------
# The decoder and framing are header-only (include/alphaloop/itch.hpp); reading
# NASDAQ's gzip sample files needs zlib.
find_package(ZLIB REQUIRED)
add_library(alphaloop_itch src/itch_file.cpp)
target_include_directories(alphaloop_itch PUBLIC include)
target_link_libraries(alphaloop_itch PUBLIC ZLIB::ZLIB)
target_compile_options(alphaloop_itch PRIVATE ${ALPHALOOP_WARNINGS})

add_executable(itch_stats tools/itch_stats.cpp)
target_link_libraries(itch_stats PRIVATE alphaloop_itch)
target_compile_options(itch_stats PRIVATE ${ALPHALOOP_WARNINGS})

add_executable(itch_survey tools/itch_survey.cpp)
target_link_libraries(itch_survey PRIVATE alphaloop_itch)
target_compile_options(itch_survey PRIVATE ${ALPHALOOP_WARNINGS})

add_executable(itch_replay tools/itch_replay.cpp)
target_link_libraries(itch_replay PRIVATE alphaloop_itch alphaloop_engine)
target_compile_options(itch_replay PRIVATE ${ALPHALOOP_WARNINGS})

add_executable(itch_audit tools/itch_audit.cpp)
target_link_libraries(itch_audit PRIVATE alphaloop_itch alphaloop_engine)
target_compile_options(itch_audit PRIVATE ${ALPHALOOP_WARNINGS})

add_executable(itch_queue tools/itch_queue.cpp)
target_link_libraries(itch_queue PRIVATE alphaloop_itch alphaloop_engine)
target_compile_options(itch_queue PRIVATE ${ALPHALOOP_WARNINGS})

# ---- Tests ----------------------------------------------------------------
if(ALPHALOOP_BUILD_TESTS)
  include(FetchContent)
  FetchContent_Declare(
    googletest
    URL https://github.com/google/googletest/archive/refs/tags/v1.15.2.zip
    DOWNLOAD_EXTRACT_TIMESTAMP TRUE
  )
  FetchContent_MakeAvailable(googletest)

  enable_testing()
  add_executable(engine_tests
    tests/test_order_book.cpp
    tests/test_matching.cpp
    tests/test_differential.cpp
    tests/test_order_book_window.cpp
    tests/test_flat_id_map.cpp
    tests/test_order_book_api.cpp
    tests/test_book_session.cpp
    tests/test_backtest.cpp
    tests/test_itch.cpp
    tests/test_feed_events.cpp
    tests/test_itch_replay.cpp
    tests/test_itch_audit.cpp
    tests/test_itch_sharded.cpp
    tests/test_itch_queue.cpp
  )
  # The browser demo's session layer (cpp/wasm/) is tested natively here.
  target_include_directories(engine_tests PRIVATE wasm bench)
  find_package(Threads REQUIRED)
  target_link_libraries(engine_tests PRIVATE alphaloop_engine alphaloop_itch GTest::gtest_main Threads::Threads)
  include(GoogleTest)
  gtest_discover_tests(engine_tests)
endif()

# ---- Benchmarks -----------------------------------------------------------
option(ALPHALOOP_BUILD_BENCH "Build benchmarks" ON)
if(ALPHALOOP_BUILD_BENCH)
  add_executable(engine_bench bench/bench_main.cpp)
  target_include_directories(engine_bench PRIVATE bench)
  target_link_libraries(engine_bench PRIVATE alphaloop_engine)
  target_compile_options(engine_bench PRIVATE ${ALPHALOOP_WARNINGS})

  # Book time on a real ITCH day (needs the sample file, kept local).
  add_executable(itch_bench bench/itch_bench.cpp)
  target_link_libraries(itch_bench PRIVATE alphaloop_itch alphaloop_engine)
  target_compile_options(itch_bench PRIVATE ${ALPHALOOP_WARNINGS})

  # The same day with the books split across threads (itch_sharded.hpp).
  find_package(Threads REQUIRED)
  add_executable(itch_parallel bench/itch_parallel.cpp)
  target_link_libraries(itch_parallel PRIVATE alphaloop_itch alphaloop_engine Threads::Threads)
  target_compile_options(itch_parallel PRIVATE ${ALPHALOOP_WARNINGS})
endif()

# ---- Python module (backtest kernel) ----------------------------------------
# Built by scripts/build_kernel.sh, which points CMake at pip's pybind11 and
# puts the module next to backtest/kernel.py.
option(ALPHALOOP_BUILD_PYTHON "Build the backtest kernel's Python module" OFF)
if(ALPHALOOP_BUILD_PYTHON)
  find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)
  find_package(pybind11 CONFIG REQUIRED)
  pybind11_add_module(_kernel python/kernel_module.cpp src/backtest.cpp)
  target_include_directories(_kernel PRIVATE include)
  target_compile_options(_kernel PRIVATE ${ALPHALOOP_WARNINGS})
  set(ALPHALOOP_PYTHON_OUT "${CMAKE_CURRENT_SOURCE_DIR}/../backtest" CACHE PATH
      "Where to put the Python module")
  set_target_properties(_kernel PROPERTIES LIBRARY_OUTPUT_DIRECTORY "${ALPHALOOP_PYTHON_OUT}")
endif()
