# Design

The main decisions behind AlphaLoop. Comments in the code refer to these numbers.

## Matching engine

| | Decision | Why |
|---|---|---|
| D-001 | Prices are integer ticks | Exact comparison and indexing, no floating-point error |
| D-002 | A simple, correct book comes before the fast one | The fast book always has something to be checked against |
| D-003 | C++17, CMake, GoogleTest | Builds from a clean checkout on macOS and Linux |
| D-004 | Strict price-time priority; trades at the resting order's price | Standard exchange behaviour |
| D-005 | The baseline uses `std::map` levels and `std::list` queues | The textbook design, easy to verify |
| D-006 | Zero-quantity orders are ignored | They can neither trade nor rest |
| D-007 | Random flows run against a reference model after every step | Finds cases nobody thinks to write by hand |
| D-008 | Both books are kept and share one test suite | Every speed-up is measured against the same baseline |
| D-009 | Pooled order nodes, index-linked queues, price levels indexed by tick | No allocation per order, and neighbouring levels sit together in memory |
| D-010 | A flat open-addressing table finds orders by id | One memory access for most lookups |
| D-011 | The caller can pass in the trade buffer | Removes the last allocation from the hot path |
| D-012 | Throughput and latency are measured in separate runs; medians of five | Reading the clock does not distort throughput |
| D-013 | CI builds with GCC and Clang, and runs sanitizers | Two compilers and runtime checks on every change |
| D-014 | The same engine is compiled to WebAssembly for the site | The live demo runs the real code |

## Backtest kernel

| | Decision | Why |
|---|---|---|
| D-015 | The C++ kernel reproduces the Python reference, pick for pick | Speed never changes a result |
| D-016 | Windows come from running sums, stored day by day | A window costs the same at any length |

## Real exchange data

| | Decision | Why |
|---|---|---|
| D-017 | Raw NASDAQ files stay local; only whole-day totals are published | Respects the data's terms |
| D-018 | A strict, header-only ITCH 5.0 decoder | A malformed message stops the run instead of passing silently |
| D-019 | A window of price levels near the market; far prices kept apart | Real books hold orders millions of ticks away |
| D-020 | One book per instrument, and the feed is the authority | Every message must land, and every book must be empty at the close |
| D-021 | Rebuilt queues are audited against the exchange's own executions | An independent check of the order of every queue |
| D-022 | 1,024 price levels per side by default | Chosen by measurement on a real day |
| D-023 | Trading days are chosen by a rule set before any is run | The days are not picked for their results |
| D-024 | The benchmarks also run on Linux x86-64 servers | Confirms the speed-up on server hardware |
| D-025 | Books are split across threads by instrument | No locks between books, and results identical to one thread |
| D-026 | One fixed-size record per order that joins the best price | Lets queue position be studied from Python |

## Scheduled paper trading

| | Decision | Why |
|---|---|---|
| P-001 | Targets are rebuilt from fresh data at each month-end | The live run uses the research code itself |
| P-002 | Daily bars come from Alpaca | One source for data and orders |
| P-003 | Dates come from the NYSE calendar | Holidays and early closes are handled |
| P-004 | Signals at the close, orders for the next open | Only data known at the time is used |
| P-005 | The ledger has its own branch | Every run is a commit, separate from the code |
| P-006 | Targets and orders are checked before anything is sent | A bad data pull cannot become an order |
| P-007 | Account values are read from the broker's daily history | One authoritative source |
| P-008 | The first rebalance starts from whatever the account holds | No manual set-up |
| P-009 | Names that stopped trading are left out and held as cash | No orders the market cannot fill |
| P-010 | More than one scheduled run per session | A delayed run does not lose the day |
| P-011 | A partial attempt is completed, never repeated | No order is sent twice |
| P-012 | No orders while the market is open | Every order fills at an open |
| P-013 | Data queries end at noon of the last day | Stays inside the data plan's window |
| P-014 | A daily check of the ledger itself | A missing day raises an alert |
