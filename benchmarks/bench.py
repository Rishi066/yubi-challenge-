"""Reproducible throughput and latency benchmark suite for SUBMISSION.md Section 6."""

from datetime import date, timedelta
from decimal import Decimal
import json
import platform
import time

from yubi_bond import BondTerms, DayCount, MarketQuote, price_bond, price_market_quotes


def _bench_single(terms: BondTerms, settlement: date, yield_rate: Decimal, iterations: int = 2000) -> dict[str, float | int]:
    latencies_us: list[float] = []
    # Warm up before sampling
    for _ in range(50):
        price_bond(terms, settlement, yield_rate)

    t_start = time.perf_counter()
    for _ in range(iterations):
        t0 = time.perf_counter()
        price_bond(terms, settlement, yield_rate)
        latencies_us.append((time.perf_counter() - t0) * 1_000_000.0)
    elapsed_sec = time.perf_counter() - t_start
    latencies_us.sort()
    return {
        "iterations": iterations,
        "bonds_per_sec": round(iterations / elapsed_sec, 1),
        "p50_us": round(latencies_us[iterations // 2], 1),
        "p95_us": round(latencies_us[int(iterations * 0.95)], 1),
        "p99_us": round(latencies_us[int(iterations * 0.99)], 1),
    }


def main() -> None:
    t5 = BondTerms(
        Decimal("100"), Decimal("0.05"), 2, date(2024, 1, 31), date(2029, 1, 31), DayCount.ACT_ACT_ISDA
    )
    t30_sa = BondTerms(
        Decimal("100"), Decimal("0.05"), 2, date(2024, 1, 31), date(2054, 1, 31), DayCount.ACT_ACT_ICMA
    )
    t30_mo = BondTerms(
        Decimal("100"), Decimal("0.05"), 12, date(2024, 1, 31), date(2054, 1, 31), DayCount.ACT_ACT_ICMA
    )
    y = Decimal("0.0475")

    quotes = [
        MarketQuote(
            instrument_id=f"Q-{idx}",
            terms=t5,
            settlement_date=date(2024, 5, 15) + timedelta(days=idx % 60),
            yield_rate=Decimal("0.045") if idx % 2 == 0 else None,
            clean_price=Decimal("101.25") if idx % 2 == 1 else None,
        )
        for idx in range(400)
    ]

    batch_results: dict[str, dict[str, float | int]] = {}
    for workers in (1, 4):
        t0 = time.perf_counter()
        price_market_quotes(quotes, workers=workers)
        elapsed_sec = time.perf_counter() - t0
        batch_results[f"workers_{workers}"] = {
            "quotes": len(quotes),
            "quotes_per_sec": round(len(quotes) / elapsed_sec, 1),
            "elapsed_ms": round(elapsed_sec * 1000.0, 1),
        }

    report = {
        "environment": {
            "python_version": platform.python_version(),
            "system": platform.system(),
            "machine": platform.machine(),
        },
        "profiles": {
            "5y_semiannual_coupon_date": _bench_single(t5, date(2024, 7, 31), y),
            "5y_semiannual_mid_period": _bench_single(t5, date(2024, 5, 15), y),
            "30y_semiannual_mid_period": _bench_single(t30_sa, date(2024, 5, 15), y),
            "30y_monthly_mid_period": _bench_single(t30_mo, date(2024, 5, 15), y),
        },
        "mixed_400_quote_batch": batch_results,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
