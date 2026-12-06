# Yubi Bond Pricing Engine

**Selected challenge:** Problem 1 – High-Precision Bond Pricing Engine.

This project provides a deterministic fixed-rate bullet bond pricing and analytics engine backed by isolated `Decimal` arithmetic and zero third-party dependencies. It handles six day-count conventions (`ACT/ACT-ISDA`, `ACT/ACT-ICMA`, `ACT/360`, `ACT/365F`, `30/360-US`, and `30E/360`), regular and single-period schedules, month-end preservation (including non-EOM Feb-28/30th schedules across leap years), optional first-coupon stubs (`SHORT_FIRST`, `LONG_FIRST`), business-day adjustments (`FOLLOWING`, `MODIFIED_FOLLOWING`, `PRECEDING` with holiday sets), yield-to-maturity inversion, analytical duration/convexity/DV01, out-of-sample batch market-quote ingestion (JSON/CSV), and log-log demand-elasticity estimation and projection.

## Execution

With Python 3.12+ (standard library only):

```sh
make run
```

To price out-of-sample market data from JSON or CSV (for example, [`data/sample_quotes.json`](data/sample_quotes.json)):

```sh
PYTHONPATH=src python3 -m yubi_bond --input data/sample_quotes.json --workers 2
```

To run inside Docker:

```sh
docker build -t yubi-bond . && docker run --rm yubi-bond
```

Run the automated test/invariant suite and reproducible benchmark suite:

```sh
make test
make bench
```

## Pricing Architecture

1. **Schedule construction (`schedule.py`)**: Generates regular coupon dates backward from maturity while retaining month-end schedules (and inferring non-EOM Feb-28/30th grids across leap years unless `end_of_month` is explicitly set), builds optional short/long first stubs, and applies business-day payment rolls.
2. **Day-count fractions (`day_count.py`)**: Computes exact signed year fractions under `ACT/ACT-ISDA`, `ACT/ACT-ICMA`, `ACT/360`, `ACT/365F`, `30/360-US` (including February end-of-month rules), and `30E/360` inside an isolated `Decimal` context.
3. **Valuation, market data & elasticity (`engine.py`, `market_data.py`)**: Runs all pricing, risk, YTM root-finding, log-log elasticity OLS (`estimate_price_elasticity`), and demand projections inside an isolated 34-digit `Decimal` context (`ROUND_HALF_EVEN`). Regular and stub bullet tails discount in $O(1)$ using closed-form geometric series with a Horner fallback near zero yield.

## Scope and Assumptions

The engine covers fixed-rate bullet instruments with constant face value, explicit market quotes (yield or clean price), and constant-elasticity demand (`Q = Q0 * (P / P0)^e`). Floating-rate resets, embedded calls/puts, sinking-fund amortization, inflation indexation, and order-book market impact are outside scope. Irregular first periods default to `StubConvention.NONE` and are rejected unless `SHORT_FIRST` or `LONG_FIRST` is explicitly specified.

## Project Layout

- `src/yubi_bond/`: immutable models, day-count conventions, schedule builder, valuation/elasticity engine, JSON/CSV market-data loader, and CLI.
- `data/`: sample out-of-sample market quotes file (`sample_quotes.json`).
- `benchmarks/`: reproducible throughput/latency benchmark runner (`make bench`).
- `tests/`: unit, published-golden, property-fuzz, edge-case, validation, and concurrency tests.
- `SUBMISSION.md`: concise technical write-up adhering to the challenge report specification.
