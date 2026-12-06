"""One-command deterministic sample valuation, market batch, and throughput check."""

import json
import time
from datetime import date
from decimal import Decimal

from .engine import demand_at_price, price_bond, price_market_quotes, risk_metrics, yield_to_maturity
from .models import BondTerms, BusinessDayConvention, DayCount, MarketQuote, StubConvention


def _fmt(value: Decimal) -> str:
    return f"{value:f}"


def main() -> None:
    sample_terms = BondTerms(
        face_value=Decimal("100"),
        annual_coupon_rate=Decimal("0.05"),
        coupon_frequency=2,
        issue_date=date(2024, 1, 31),
        maturity_date=date(2029, 1, 31),
        day_count=DayCount.ACT_ACT_ISDA,
    )
    settlement = date(2024, 7, 31)
    sample_yield = Decimal("0.0475")

    result = price_bond(sample_terms, settlement, sample_yield)
    metrics = risk_metrics(sample_terms, settlement, sample_yield)
    implied_ytm = yield_to_maturity(sample_terms, settlement, result.clean_price)
    sample_demand = demand_at_price(
        Decimal("1000"), Decimal("100"), result.clean_price, Decimal("-1.25")
    )

    quotes = [
        MarketQuote(
            instrument_id="CORP-5Y-ISDA",
            terms=sample_terms,
            settlement_date=settlement,
            yield_rate=sample_yield,
            reference_quantity=Decimal("1000"),
            reference_price=Decimal("100"),
            elasticity=Decimal("-1.25"),
        ),
        MarketQuote(
            instrument_id="UST-5Y-ICMA-PX",
            terms=BondTerms(
                face_value=Decimal("100"),
                annual_coupon_rate=Decimal("0.045"),
                coupon_frequency=2,
                issue_date=date(2024, 5, 15),
                maturity_date=date(2029, 5, 15),
                day_count=DayCount.ACT_ACT_ICMA,
            ),
            settlement_date=date(2024, 8, 20),
            clean_price=Decimal("99.25000000"),
        ),
        MarketQuote(
            instrument_id="STUB-30360-MODFOL",
            terms=BondTerms(
                face_value=Decimal("1000"),
                annual_coupon_rate=Decimal("0.06"),
                coupon_frequency=4,
                issue_date=date(2024, 2, 15),
                maturity_date=date(2027, 3, 31),
                day_count=DayCount.THIRTY_360_US,
                stub_convention=StubConvention.SHORT_FIRST,
                business_day_convention=BusinessDayConvention.MODIFIED_FOLLOWING,
            ),
            settlement_date=date(2024, 4, 15),
            yield_rate=Decimal("0.058"),
        ),
    ]
    batch = price_market_quotes(quotes, workers=2)

    # Brief deterministic throughput check (30Y mid-period semiannual bond)
    bench_terms = BondTerms(
        face_value=Decimal("100"),
        annual_coupon_rate=Decimal("0.05"),
        coupon_frequency=2,
        issue_date=date(2024, 1, 31),
        maturity_date=date(2054, 1, 31),
        day_count=DayCount.ACT_ACT_ICMA,
    )
    bench_settle = date(2024, 5, 15)
    iterations = 1000
    latencies_us: list[float] = []
    t_start = time.perf_counter()
    for _ in range(iterations):
        t0 = time.perf_counter()
        price_bond(bench_terms, bench_settle, Decimal("0.0475"))
        latencies_us.append((time.perf_counter() - t0) * 1_000_000.0)
    elapsed_sec = time.perf_counter() - t_start
    latencies_us.sort()

    payload = {
        "settlement_date": result.settlement_date.isoformat(),
        "clean_price": _fmt(result.clean_price),
        "dirty_price": _fmt(result.dirty_price),
        "accrued_interest": _fmt(result.accrued_interest),
        "remaining_cashflows": result.cashflow_count,
        "implied_ytm_roundtrip": _fmt(implied_ytm),
        "risk_metrics": {
            "macaulay_duration": _fmt(metrics.macaulay_duration),
            "modified_duration": _fmt(metrics.modified_duration),
            "convexity": _fmt(metrics.convexity),
            "dv01": _fmt(metrics.dv01),
        },
        "demand_at_clean_price": _fmt(sample_demand),
        "market_batch": [
            {
                "instrument_id": item.instrument_id,
                "clean_price": _fmt(item.pricing.clean_price),
                "dirty_price": _fmt(item.pricing.dirty_price),
                "accrued_interest": _fmt(item.pricing.accrued_interest),
                "yield_rate": _fmt(item.yield_rate),
                "modified_duration": _fmt(item.risk.modified_duration),
                "elasticity_demand": _fmt(item.elasticity_demand) if item.elasticity_demand is not None else None,
            }
            for item in batch
        ],
        "throughput_30y_mid_period": {
            "iterations": iterations,
            "bonds_per_sec": round(iterations / elapsed_sec, 1),
            "p50_us": round(latencies_us[iterations // 2], 2),
            "p95_us": round(latencies_us[int(iterations * 0.95)], 2),
            "p99_us": round(latencies_us[int(iterations * 0.99)], 2),
        },
    }
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
