"""Run a small, reproducible sample valuation."""

import json
from datetime import date
from decimal import Decimal

from .engine import price_bond
from .models import BondTerms, DayCount


def main() -> None:
    terms = BondTerms(
        face_value=Decimal("100"),
        annual_coupon_rate=Decimal("0.05"),
        coupon_frequency=2,
        issue_date=date(2024, 1, 31),
        maturity_date=date(2029, 1, 31),
        day_count=DayCount.ACT_ACT_ISDA,
    )
    result = price_bond(terms, date(2024, 7, 31), Decimal("0.0475"))
    print(json.dumps({
        "settlement_date": result.settlement_date.isoformat(),
        "clean_price": str(result.clean_price),
        "dirty_price": str(result.dirty_price),
        "accrued_interest": str(result.accrued_interest),
        "remaining_cashflows": result.cashflow_count,
    }, indent=2))


if __name__ == "__main__":
    main()
