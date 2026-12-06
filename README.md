# Yubi Bond Pricing Engine

**Selected challenge:** Problem 1 – High-Precision Bond Pricing Engine.

This project prices fixed-rate bullet bonds with deterministic `Decimal` arithmetic. The initial scope is deliberately explicit: regular coupon schedules, month-end preservation, nominal annual yield compounded at coupon frequency, and four day-count conventions (`ACT/ACT-ISDA`, `ACT/360`, `ACT/365F`, and `30/360-US`). It returns clean price, dirty price, accrued interest, and the number of remaining cash flows. A separate constant-elasticity function provides a small demand scenario calculation.

## Run it

With Python 3.12 or later and no third-party packages:

```sh
make run
```

The command prints a sample valuation as JSON. To run in Docker:

```sh
docker build -t yubi-bond . && docker run --rm yubi-bond
```

Run the invariant suite with `make test`.

## How the price is built

1. Generate coupon dates backward from maturity in calendar months, retaining month-end schedules.
2. Select payments after settlement and calculate accrued coupon using the selected day-count convention.
3. Discount each remaining coupon and principal payment by `(1 + yield / frequency) ** (frequency * year_fraction)`.
4. Subtract accrued interest from dirty price to get clean price.

All inputs are explicit; invalid dates, unsupported frequencies, non-positive face values, and yields at or below the compounding boundary are rejected. Amounts are rounded to eight decimal places at the output boundary.

## Scope and assumptions

This implementation does not model floating-rate coupons, calls, amortization, stubs, holiday calendars, business-day adjustment, settlement lag, inflation linkage, or dealer bid/ask. Issue dates must align with the regular maturity-anchored coupon schedule; unsupported stubs are rejected. Named day-count conventions control accrued-interest fractions, while discounting uses coupon-period timing and the selected yield compounding frequency. These conventions should be matched to an instrument's term sheet before production use. The elasticity function is a simple power-law scenario, not an execution or market-impact model. The sample is illustrative, not investment advice or a benchmark claim.

## Project layout

- `src/yubi_bond/`: terms, date conventions, schedule generation, valuation, and sample CLI.
- `tests/`: day-count, schedule, pricing, and invariant checks.
- `SUBMISSION.md`: concise technical defense note following the assignment template.

