Submission Header: Problem 1 – High-Precision Bond Pricing Engine
Candidate Name: Rishi Karthikeya
Institution & Roll Identifier: VIT-AP | 23BCE9762
GitHub Repository Link: https://github.com/Rishi066/yubi-challenge-
Target Commit Hash: fd64f3117f8071fb373cb4ea27b9cdf08a448c01

## 1. Problem Definition

Build a deterministic, high-throughput fixed-income pricing engine translating bond term sheets, settlement dates, and out-of-sample market quotes into reproducible prices, yield-to-maturity, risk sensitivities, cash-flow schedules, and demand-elasticity estimates without floating-point drift.

## 2. Solution Approach with usecase

A desk supplies market quotes in JSON/CSV via `python -m yubi_bond --input data/sample_quotes.json` (or `make run` for the bundled benchmark run). Pipeline: (1) parse and validate finite terms and dates; (2) build maturity-anchored accrual periods and business-day-adjusted payment dates; (3) compute convention-specific accrued interest; (4) discount remaining cash flows in $O(1)$ inside an isolated 34-digit `Decimal` context; (5) solve YTM via safeguarded Newton-Raphson when quoted by clean price, compute duration/convexity/DV01, and fit/project log-log demand elasticity.

Trade-off: Pure stdlib `Decimal` trades raw float SIMD speed for bit-exact financial rounding and zero third-party dependency failures.

## 3. User Interface Design

`make run` prints structured JSON (sample valuation, YTM round-trip, sensitivities, estimated elasticity, batch quotes, and 30Y throughput). Passing `--input <file.json|file.csv>` evaluates arbitrary out-of-sample quote batches, while `make bench` runs [`benchmarks/bench.py`](benchmarks/bench.py). Library calls (`price_bond`, `yield_to_maturity`, `risk_metrics`, `cashflow_schedule`, `estimate_price_elasticity`, `demand_at_price`, `price_market_quotes`) cleanly wrap behind services.

## 4. System Architecture & Technical Approach

`models.py` enforces finite `Decimal` and strict `date` invariants via frozen dataclasses. `schedule.py` steps backward in calendar months from maturity, infers non-EOM Feb-28/30th grids across leap years when `end_of_month=None`, supports `NONE`/`SHORT_FIRST`/`LONG_FIRST` stubs, and applies `FOLLOWING`/`MODIFIED_FOLLOWING`/`PRECEDING` holiday rolls. `day_count.py` implements `ACT/ACT-ISDA`, `ACT/ACT-ICMA`, `ACT/360`, `ACT/365F`, `30/360-US` (with SIA Feb EOM rules), and `30E/360`.

`engine.py` evaluates closed-form bullet discounting `pv = c * (base / r) * (1 - base^-N) + F * base^-(N-1)` scaled by `base^-w` (Horner fallback for `|r| < 1e-8`), matching summed cash flows within `1e-30`. `estimate_price_elasticity` fits log-log OLS over `(price, quantity)` pairs in `Decimal`.

## 5. Invariants, Concurrency & Edge Conditions

28 tests (including a 300-bond seeded property suite, published US Treasury street-convention parity, extreme YTM inversions, weekend-roll settlement windows, and 8-thread contention) verify: `clean + accrued == dirty`; caller `decimal.getcontext()` isolation; exact par pricing on coupon dates; strict monotonicity and convexity; YTM round-trip parity (`<= 1e-8`); and rejection of `NaN`, `Infinity`, `bool` frequencies, `datetime`, invalid conventions, and unexpected stubs.

## 6. Empirical Benchmarks & Performance Metrics

Reproducible via `make bench` (`benchmarks/bench.py`, 2,000 iterations/profile after 50-call warmup; numbers vary slightly by CPU and container vs host Python `3.12.8-slim`). Measured on Python `3.12.0` (`arm64` Darwin, zero third-party deps):
- **5Y semiannual (coupon date)**: `55,955.1` bonds/sec | `p50=17.5 µs`, `p95=18.7 µs`, `p99=27.0 µs`.
- **5Y semiannual (mid-period)**: `17,436.9` bonds/sec | `p50=56.5 µs`, `p95=60.8 µs`, `p99=71.8 µs`.
- **30Y semiannual (mid-period, 60 flows)**: `8,940.6` bonds/sec | `p50=110.1 µs`, `p95=120.2 µs`, `p99=132.1 µs` (~21x over initial `430.6`/sec).
- **30Y monthly (mid-period, 360 flows)**: `2,177.2` bonds/sec | `p50=453.4 µs`, `p95=487.7 µs`, `p99=522.1 µs`.
- **400-quote mixed batch** (yield + price YTM + risk): `2,062.6` quotes/sec (`193.9 ms`, `workers=1`) vs `2,031.8` quotes/sec (`workers=4`).

## 7. Trade-Off Analysis & Scalability Limits

Building full `CouponPeriod` objects per call trades ~50–400 µs of allocation for cash-flow auditability. Closed-form geometric discounting optimizes bullet tails, whereas non-level amortization would require an iterative schedule sum.

At 10x scale, `workers=1` vs `workers=4` parity proves CPython's GIL prevents multi-threaded CPU speedup on pure-Python `Decimal`, and schedule allocation dominates 30Y monthly runtime (`453 µs`). Remediation: shard across `ProcessPoolExecutor` workers (or move core math to Rust/Cython) and cache unadjusted schedules keyed by `(issue_date, maturity_date, frequency, end_of_month)`.

## 8. AI Assistance Audit Log

OpenAI Codex wrote initial scaffolding; Antigravity (Gemini 4 Hydrogen) audited invariants and hardening; Claude reviewed edge cases. Five concrete defects were diagnosed and fixed:
1. `has_regular_first_period` checked `first_coupon < maturity_date`, wrongly rejecting single-period regular bonds.
2. `price_bond` computed `periodic_yield`, `year_fraction`, and `accrued` outside `localcontext()`, leaking caller precision.
3. Period-ratio accrual cancelled `360`/`365` denominators (`ACT/360 == ACT/365F`), `30/360-US` omitted Feb EOM rules, and unknown conventions fell through to `ACT/ACT-ISDA`.
4. Per-cashflow `Decimal ** periods` throttled 30Y bonds to `430.6`/sec; replaced with $O(1)$ tail discounting.
5. Non-EOM Feb-28 schedules ending in non-leap years (`2032-02-28` -> `2033-02-28`) inferred `EOM=True` and failed as stubs; added constant-day fallback inference when `end_of_month=None`.
