"""Core types, conventions, and validation primitives for the bond pricing engine."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_EVEN, Context, localcontext
from enum import Enum

CALCULATION_PRECISION = 34
PRICE_QUANTUM = Decimal("0.00000001")
YIELD_QUANTUM = Decimal("0.000000000001")


def calculation_context():
    """Return a deterministic Decimal localcontext isolated from caller state."""
    return localcontext(Context(prec=CALCULATION_PRECISION, rounding=ROUND_HALF_EVEN))


def validate_exact_date(value: object, name: str) -> date:
    """Validate that a value is a datetime.date (and not a datetime.datetime)."""
    if not isinstance(value, date) or isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime.date instance")
    return value


def validate_finite_decimal(value: object, name: str) -> Decimal:
    """Validate that a value is a finite Decimal instance."""
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be a Decimal instance")
    if not value.is_finite():
        raise ValueError(f"{name} must be finite")
    return value


class DayCount(str, Enum):
    """Supported fixed-income day-count conventions."""

    ACT_ACT_ISDA = "ACT/ACT-ISDA"
    ACT_ACT_ICMA = "ACT/ACT-ICMA"
    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    THIRTY_360_US = "30/360-US"
    THIRTY_E_360 = "30E/360"


class StubConvention(str, Enum):
    """Handling for irregular first coupon periods."""

    NONE = "NONE"
    SHORT_FIRST = "SHORT_FIRST"
    LONG_FIRST = "LONG_FIRST"


class BusinessDayConvention(str, Enum):
    """Payment date adjustment rules for weekends and holidays."""

    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"


@dataclass(frozen=True)
class BondTerms:
    """Immutable fixed-rate bullet bond term sheet."""

    face_value: Decimal
    annual_coupon_rate: Decimal
    coupon_frequency: int
    issue_date: date
    maturity_date: date
    day_count: DayCount = DayCount.ACT_ACT_ISDA
    stub_convention: StubConvention = StubConvention.NONE
    business_day_convention: BusinessDayConvention = BusinessDayConvention.UNADJUSTED
    end_of_month: bool | None = None
    holidays: frozenset[date] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        validate_finite_decimal(self.face_value, "face_value")
        validate_finite_decimal(self.annual_coupon_rate, "annual_coupon_rate")
        if self.face_value <= 0:
            raise ValueError("face_value must be positive")
        if self.annual_coupon_rate < 0:
            raise ValueError("annual_coupon_rate cannot be negative")
        if isinstance(self.coupon_frequency, bool) or self.coupon_frequency not in (1, 2, 4, 12):
            raise ValueError("coupon_frequency must be 1, 2, 4, or 12")
        validate_exact_date(self.issue_date, "issue_date")
        validate_exact_date(self.maturity_date, "maturity_date")
        if self.maturity_date <= self.issue_date:
            raise ValueError("maturity_date must follow issue_date")
        if self.end_of_month is not None and not isinstance(self.end_of_month, bool):
            raise TypeError("end_of_month must be a bool or None")

        try:
            object.__setattr__(self, "day_count", DayCount(self.day_count))
        except ValueError as exc:
            raise ValueError(f"Unsupported day_count convention: {self.day_count!r}") from exc
        try:
            object.__setattr__(self, "stub_convention", StubConvention(self.stub_convention))
        except ValueError as exc:
            raise ValueError(f"Unsupported stub_convention: {self.stub_convention!r}") from exc
        try:
            object.__setattr__(
                self,
                "business_day_convention",
                BusinessDayConvention(self.business_day_convention),
            )
        except ValueError as exc:
            raise ValueError(
                f"Unsupported business_day_convention: {self.business_day_convention!r}"
            ) from exc

        normalized_holidays = frozenset(
            validate_exact_date(holiday, "holiday") for holiday in self.holidays
        )
        object.__setattr__(self, "holidays", normalized_holidays)


@dataclass(frozen=True)
class CashFlow:
    """Single scheduled coupon and/or principal cash flow."""

    payment_date: date
    accrual_start: date
    accrual_end: date
    coupon: Decimal
    principal: Decimal
    total: Decimal
    is_stub: bool = False


@dataclass(frozen=True)
class PricingResult:
    """Primary bond valuation output quantized to 8 decimal places."""

    settlement_date: date
    clean_price: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    cashflow_count: int


@dataclass(frozen=True)
class RiskMetrics:
    """Analytical yield sensitivities quantized to 8 decimal places."""

    macaulay_duration: Decimal
    modified_duration: Decimal
    convexity: Decimal
    dv01: Decimal


@dataclass(frozen=True)
class MarketQuote:
    """Market data quote driving either yield-to-price or price-to-YTM evaluation."""

    instrument_id: str
    terms: BondTerms
    settlement_date: date
    yield_rate: Decimal | None = None
    clean_price: Decimal | None = None
    reference_quantity: Decimal | None = None
    reference_price: Decimal | None = None
    elasticity: Decimal | None = None

    def __post_init__(self) -> None:
        if not self.instrument_id:
            raise ValueError("instrument_id must be non-empty")
        validate_exact_date(self.settlement_date, "settlement_date")
        if (self.yield_rate is None) == (self.clean_price is None):
            raise ValueError("Specify exactly one of yield_rate or clean_price")
        if self.yield_rate is not None:
            validate_finite_decimal(self.yield_rate, "yield_rate")
        if self.clean_price is not None:
            validate_finite_decimal(self.clean_price, "clean_price")


@dataclass(frozen=True)
class QuoteValuation:
    """Batch valuation output pairing price, yield, risk, and optional demand."""

    instrument_id: str
    pricing: PricingResult
    yield_rate: Decimal
    risk: RiskMetrics
    elasticity_demand: Decimal | None = None
