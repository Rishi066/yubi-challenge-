"""CLI entry point for sample valuations and out-of-sample JSON/CSV quote batches."""

import argparse
from datetime import date
from decimal import Decimal
import json
import time

from .engine import (
    demand_at_price,
    estimate_price_elasticity,
    price_bond,
    price_market_quotes,
    risk_metrics,
    yield_to_maturity,
)
from .market_data import load_market_quotes
from .models import BondTerms, BusinessDayConvention, DayCount, MarketQuote, QuoteValuation, StubConvention


def _fmt(value: Decimal) -> str:
    return f"{value:f}"


def _serialize_valuation(item: QuoteValuation) -> dict[str, object]:
    return {
        "instrument_id": item.instrument_id,
        "settlement_date": item.pricing.settlement_date.isoformat(),
        "clean_price": _fmt(item.pricing.clean_price),
        "dirty_price": _fmt(item.pricing.dirty_price),
        "accrued_interest": _fmt(item.pricing.accrued_interest),
        "remaining_cashflows": item.pricing.cashflow_count,
        "yield_rate": _fmt(item.yield_rate),
        "risk_metrics": {
            "macaulay_duration": _fmt(item.risk.macaulay_duration),
            "modified_duration": _fmt(item.risk.modified_duration),
            "convexity": _fmt(item.risk.convexity),
            "dv01": _fmt(item.risk.dv01),
        },
        "elasticity_demand": _fmt(item.elasticity_demand) if item.elasticity_demand is not None else None,
    }


def _run_sample() -> dict[str, object]:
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

    observed_demand_curve = [
        (Decimal("100.00"), Decimal("1000.00")),
        (Decimal("101.00"), Decimal("987.64")),
        (Decimal("102.00"), Decimal("975.56")),
    ]
    estimated_elasticity = estimate_price_elasticity(observed_demand_curve)
    sample_demand = demand_at_price(
        Decimal("1000"), Decimal("100"), result.clean_price, estimated_elasticity
    )

    quotes = [
        MarketQuote(
            instrument_id="CORP-5Y-ISDA",
            terms=sample_terms,
            settlement_date=settlement,
            yield_rate=sample_yield,
            reference_quantity=Decimal("1000"),
            reference_price=Decimal("100"),
            elasticity=estimated_elasticity,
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

    return {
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
        "estimated_elasticity": _fmt(estimated_elasticity),
        "demand_at_clean_price": _fmt(sample_demand),
        "market_batch": [_serialize_valuation(item) for item in batch],
        "throughput_30y_mid_period": {
            "iterations": iterations,
            "bonds_per_sec": round(iterations / elapsed_sec, 1),
            "p50_us": round(latencies_us[iterations // 2], 2),
            "p95_us": round(latencies_us[int(iterations * 0.95)], 2),
            "p99_us": round(latencies_us[int(iterations * 0.99)], 2),
        },
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="yubi_bond",
        description="Deterministic high-precision bond pricing engine.",
    )
    parser.add_argument(
        "--input",
        help="Optional path to out-of-sample .json or .csv market quotes file.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Worker count for batch quote valuation (default: 1).",
    )
    args = parser.parse_args(argv)

    if args.input:
        quotes = load_market_quotes(args.input)
        t0 = time.perf_counter()
        results = price_market_quotes(quotes, workers=args.workers)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        payload: dict[str, object] = {
            "source": args.input,
            "quote_count": len(results),
            "elapsed_ms": round(elapsed_ms, 2),
            "valuations": [_serialize_valuation(item) for item in results],
        }
    else:
        payload = _run_sample()

    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
