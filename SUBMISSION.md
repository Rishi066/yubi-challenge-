# Problem 1 – High-Precision Bond Pricing Engine

Candidate Name: Rishi Karthikeya
Institution & Roll Identifier: VIT-AP | 23BCE9762
GitHub Repository Link: https://github.com/Rishi066/yubi-challenge-
Target Commit Hash: [Fill in the final commit SHA after the submission branch is frozen]

## 1. Problem Definition

Build a repeatable price for a fixed-rate bond from its terms, settlement date, and market yield. Pricing needs consistent cash-flow dates, accrual conventions, and discounting. A result should expose clean price, dirty price, and accrued interest so reviewers can reconcile it.

## 2. Solution Approach with use case

The sample run constructs a bond, supplies a settlement date and yield, then prints a JSON valuation. The engine validates terms, builds coupon dates, selects future payments, calculates accrued interest, discounts the cash flows, and derives clean price. The implementation uses the Python standard library to keep setup small and arithmetic in `Decimal` for reproducibility. This initial scope favors a clearly bounded, auditable fixed-rate instrument over broad but under-specified product coverage.

## 3. User Interface Design

The first interface is a one-command sample (`make run`) with a JSON result. The pricing API accepts typed terms and returns a typed result; a future service can wrap it without changing the calculation core.

## 4. System Architecture & Technical Approach

`models.py` holds immutable terms and results, `schedule.py` handles calendar-month coupon dates, `day_count.py` implements four named fractions, and `engine.py` performs accrual, discounting, and the demand scenario. A coupon schedule is generated backward from maturity, which preserves the maturity anchor and month-end pattern. Cash flows are discounted with nominal yield compounded at coupon frequency. The optional demand curve is `Q = Q0 * (P/P0)^e`; it is a transparent scenario tool rather than a market impact model.

## 5. Invariants, Concurrency & Edge Conditions

The engine rejects settlement outside `[issue, maturity)`, invalid face values and coupons, unsupported frequencies, and yields at or below `-frequency`. Tests check clean plus accrued equals dirty, price decreases as yield increases, a par coupon bond prices near par on a coupon date, month-end schedule behavior, leap-year day-count splitting, and demand direction. The core is stateless and safe to call concurrently; each calculation uses local Decimal context. Tests are run with `make test`.

## 6. Empirical Benchmarks & Performance Metrics

No throughput or latency benchmark is claimed. The shipped evidence is correctness-oriented unit and invariant tests, not a statistically valid performance study. The sample uses face value 100, 5% annual coupon, semiannual coupons, ACT/ACT-ISDA, issue date 2024-01-31, maturity 2029-01-31, settlement 2024-07-31, and yield 4.75%. Runtime is Python 3.12 with no third-party dependencies.

## 7. Trade-Off Analysis & Scalability Limits

Decimal arithmetic and explicit convention code improve auditability but are slower than vectorized floating-point pricing. Schedule construction is linear in the number of coupon periods and pricing is linear in remaining cash flows. At ten times the portfolio size, independent bonds can be processed in a worker pool; shared market-data normalization and serialization would likely become the first bottlenecks. Before scaling, benchmark representative maturities and workloads, then profile rather than assume a bottleneck.

## 8. AI Assistance Audit Log

OpenAI Codex assisted with implementation and review. During design review, the first schedule sketch used fixed day offsets between coupons, which would drift from calendar coupon dates and mishandle month ends. That approach was replaced with calendar-month stepping anchored at maturity, and a month-end regression test was added. The implementation and its limitations should be reviewed by the candidate before submission.
