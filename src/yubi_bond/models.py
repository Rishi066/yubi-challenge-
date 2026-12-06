"""Core types for the pricing engine."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class DayCount(str, Enum):
    ACT_ACT_ISDA = "ACT/ACT-ISDA"
    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    THIRTY_360_US = "30/360-US"


@dataclass(frozen=True)
class BondTerms:
    face_value: Decimal
    annual_coupon_rate: Decimal
    coupon_frequency: int
    issue_date: date
    maturity_date: date
    day_count: DayCount = DayCount.ACT_ACT_ISDA

    def __post_init__(self) -> None:
        if self.face_value <= 0:
            raise ValueError("face_value must be positive")
        if self.annual_coupon_rate < 0:
            raise ValueError("annual_coupon_rate cannot be negative")
        if self.coupon_frequency not in (1, 2, 4, 12):
            raise ValueError("coupon_frequency must be 1, 2, 4, or 12")
        if self.maturity_date <= self.issue_date:
            raise ValueError("maturity_date must follow issue_date")


@dataclass(frozen=True)
class PricingResult:
    settlement_date: date
    clean_price: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    cashflow_count: int

