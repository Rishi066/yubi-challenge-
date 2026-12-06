Submission Header: Problem 1 – High-Precision Bond Pricing Engine
Candidate Name: Rishi Karthikeya
Institution & Roll Identifier: VIT-AP | 23BCE9762
GitHub Repository Link: https://github.com/Rishi066/yubi-challenge-
Target Commit Hash: 893c20e74d48015ad2b317e98714fdab2e3fcb9e

## 1. Problem Definition

Build a deterministic, high-throughput fixed-income pricing engine that translates bond term sheets, settlement dates, and market quotes into reproducible valuations, risk sensitivities, cash-flow schedules, and demand-elasticity estimates without floating-point drift.

## 2. Solution Approach with usecase

A trading or treasury desk supplies typed term sheets and market quotes (`yield_rate` or `clean_price`), and executes `make run` or calls the library API. Step-by-step: (1) validate finite terms and dates; (2) construct maturity-anchored accrual periods and business-day-adjusted payment dates; (3) compute convention-specific accrued interest; (4) discount remaining cash flows in $O(1)$ inside an isolated 34-digit `Decimal` context; (5) invert YTM via safeguarded Newton-Raphson when quoted in clean price, compute duration/convexity/DV01, and evaluate constant-elasticity demand.

Trade-off: Using pure Python `Decimal` over native floats sacrifices raw SIMD speed for bit-exact financial rounding and zero third-party dependency pinning failures.

## 3. User Interface Design

The primary entry point is `make run` (`python -m yubi_bond`), printing structured JSON for the sample bond, YTM round-trip check, risk sensitivities, multi-convention market batch, and a live 30-year throughput benchmark. The underlying API (`price_bond`, `yield_to_maturity`, `risk_metrics`, `cashflow_schedule`, `price_market_quotes`, `demand_at_price`) uses immutable dataclasses cleanly decouplable behind a microservice.

## 4. System Architecture & Technical Approach

`models.py` enforces finite `Decimal` and strict `date` invariants via immutable dataclasses. `schedule.py` walks backward in calendar months from maturity to preserve end-of-month alignment, handles `NONE`/`SHORT_FIRST`/`LONG_FIRST` stubs, and applies `FOLLOWING`/`MODIFIED_FOLLOWING`/`PRECEDING` rolls with holiday sets. `day_count.py` implements `ACT/ACT-ISDA`, `ACT/ACT-ICMA`, `ACT/360`, `ACT/365F`, `30/360-US` (with SIA February EOM rules), and `30E/360`.

In `engine.py`, closed-form bullet discounting evaluates `pv = c * (base / r) * (1 - base^-N) + F * base^-(N-1)` scaled by `base^-w` for first-period fraction `w`, falling back to Horner's rule when `|r| < 1e-8` to prevent cancellation. This eliminates $N$ per-cashflow fractional exponentiations (`exp(ln(...))`) while matching summed cash-flow discounting to `<= 1e-30`. Yield inversion uses bracketed Newton-Raphson with bisection fallback. Demand follows `Q = Q0 * (P / P0)^e`.

## 5. Invariants, Concurrency & Edge Conditions

Guaranteed invariants: `clean_price + accrued_interest == dirty_price` to 8 decimal places; caller `decimal.getcontext()` isolation (tested at `prec=4, ROUND_DOWN`); exact par pricing (`100.00000000`) on coupon dates across all frequencies and conventions; strict negative yield monotonicity and positive convexity; YTM round-trip parity within `1e-8`; rejection of `NaN`, `Infinity`, `bool` frequencies, `datetime` inputs, invalid conventions, `yield <= -frequency`, and unexpected stubs. Core functions hold zero shared mutable state, making parallel batch execution bit-identical to sequential execution.

## 6. Empirical Benchmarks & Performance Metrics

Measured on Python `3.12.0` (`arm64`, macOS, zero third-party packages), 2,000 iterations per single-bond profile (`4.75%` yield, 34-digit `Decimal`):
- **5Y semiannual (coupon date)**: `55,022.4` bonds/sec | `p50=17.7 µs`, `p95=19.2 µs`, `p99=23.6 µs`.
- **5Y semiannual (mid-period)**: `17,319.7` bonds/sec | `p50=56.7 µs`, `p95=61.4 µs`, `p99=73.4 µs`.
- **30Y semiannual (mid-period, 60 cashflows)**: `8,906.8` bonds/sec | `p50=110.3 µs`, `p95=120.1 µs`, `p99=130.9 µs` (up ~21x from `430.6` bonds/sec prior to $O(1)$ discounting and single-pass schedule building).
- **30Y monthly (mid-period, 360 cashflows)**: `2,192.0` bonds/sec | `p50=451.1 µs`, `p95=482.4 µs`, `p99=506.4 µs`.
- **Mixed 400-quote market batch** (50% yield-quoted, 50% clean-price YTM solve + full risk metrics): `2,058.1` quotes/sec (`194.4 ms`, `workers=1`) vs. `2,023.6` quotes/sec (`workers=4`).

## 7. Trade-Off Analysis & Scalability Limits

Building full `CouponPeriod` objects per call trades ~50–400 µs of schedule allocation for auditability and explicit cash-flow inspection. Closed-form geometric discounting trades generality for $O(1)$ speed on bullet tails (non-level amortizing schedules would require the general iterative path).

At 10x scale, the empirical `workers=1` vs. `workers=4` parity exposes two concrete bottlenecks: CPython's GIL blocks multi-threaded CPU scaling on pure-Python `Decimal` math, and repeated `build_coupon_periods` reconstruction dominates 30Y monthly latency (`451 µs`). Remediation: shard independent instruments across `ProcessPoolExecutor` workers (or move the hot loop to Rust/Cython fixed-point) and cache unadjusted schedules keyed by `(issue_date, maturity_date, frequency, end_of_month)`.

## 8. AI Assistance Audit Log

OpenAI Codex assisted initial scaffolding, and Antigravity (Gemini 4 Hydrogen) conducted invariant auditing, optimization, and hardening. Four concrete flaws in earlier iterations were diagnosed and fixed:
1. `has_regular_first_period` checked `first_coupon < maturity_date`, erroneously rejecting all valid single-period regular bonds (e.g., 1Y annual, 6M semiannual) as stubs; corrected to accept equality.
2. `price_bond` computed `periodic_yield`, `year_fraction`, and `accrued` outside `localcontext()`, leaking caller rounding/precision into results; isolated all calculations inside `Context(prec=34)`.
3. Dividing `elapsed_period / full_period` cancelled `360` and `365` denominators, making `ACT/360` and `ACT/365F` identical, while `30/360-US` omitted SIA February end-of-month rules and `year_fraction` silently defaulted unknown strings to `ACT/ACT-ISDA`; separated nominal accrual from `ACT/ACT-ICMA`, added Feb EOM rules, and added strict validation.
4. Per-cashflow `Decimal ** periods` caused 30Y throughput to stall at `430.6` bonds/sec; replaced with $O(1)$ tail discounting.
