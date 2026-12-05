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

if(ALPHALOOP_SANITIZE)
  add_compile_options(-fsanitize=address,undefined -fno-omit-frame-pointer)
  add_link_options(-fsanitize=address,undefined)
endif()

# ---- Engine library -------------------------------------------------------
add_library(alphaloop_engine
  src/order_book.cpp
  src/map_order_book.cpp
)
target_include_directories(alphaloop_engine PUBLIC include)
target_compile_options(alphaloop_engine PRIVATE -Wall -Wextra -Wpedantic)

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
  )
  target_link_libraries(engine_tests PRIVATE alphaloop_engine GTest::gtest_main)
  include(GoogleTest)
  gtest_discover_tests(engine_tests)
endif()

# ---- Benchmarks -----------------------------------------------------------
option(ALPHALOOP_BUILD_BENCH "Build benchmarks" ON)
if(ALPHALOOP_BUILD_BENCH)
  add_executable(engine_bench bench/bench_main.cpp)
  target_include_directories(engine_bench PRIVATE bench)
  target_link_libraries(engine_bench PRIVATE alphaloop_engine)
  target_compile_options(engine_bench PRIVATE -Wall -Wextra -Wpedantic)
endif()
