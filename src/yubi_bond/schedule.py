"""Calendar-month coupon schedule generation and business-day adjustments."""

from dataclasses import dataclass
from datetime import date, timedelta

from .day_count import days_in_month
from .models import BondTerms, BusinessDayConvention, StubConvention, validate_exact_date


@dataclass(frozen=True)
class CouponPeriod:
    """Single accrual and payment period on a bond schedule."""

    accrual_start: date
    accrual_end: date
    payment_date: date
    ref_start: date
    ref_end: date
    split_date: date | None = None
    is_stub: bool = False


def adjust_business_day(
    target: date,
    convention: BusinessDayConvention,
    holidays: frozenset[date] = frozenset(),
) -> date:
    """Adjust ``target`` according to ``convention`` and ``holidays``."""
    validate_exact_date(target, "target")
    resolved = BusinessDayConvention(convention)
    if resolved == BusinessDayConvention.UNADJUSTED:
        return target

    if resolved == BusinessDayConvention.FOLLOWING:
        return _step_business_day(target, 1, holidays)
    if resolved == BusinessDayConvention.PRECEDING:
        return _step_business_day(target, -1, holidays)
    if resolved == BusinessDayConvention.MODIFIED_FOLLOWING:
        shifted = _step_business_day(target, 1, holidays)
        if shifted.month != target.month:
            return _step_business_day(target, -1, holidays)
        return shifted
    raise ValueError(f"Unsupported business_day_convention: {convention!r}")


def coupon_dates(
    issue_date: date,
    maturity_date: date,
    frequency: int,
    *,
    end_of_month: bool | None = None,
) -> list[date]:
    """Build unadjusted regular coupon dates backward from maturity, including maturity."""
    dates, _ = _backward_regular_dates(issue_date, maturity_date, frequency, end_of_month)
    return dates


def has_regular_first_period(
    issue_date: date,
    maturity_date: date,
    frequency: int,
    *,
    end_of_month: bool | None = None,
) -> bool:
    """Return True when ``issue_date`` sits directly on the maturity-anchored grid."""
    _, prior_anchor = _backward_regular_dates(issue_date, maturity_date, frequency, end_of_month)
    return prior_anchor == issue_date


def build_coupon_periods(terms: BondTerms) -> list[CouponPeriod]:
    """Generate validated accrual periods and adjusted payment dates in one pass."""
    reg_dates, prior_anchor = _backward_regular_dates(
        terms.issue_date,
        terms.maturity_date,
        terms.coupon_frequency,
        terms.end_of_month,
    )
    has_stub = prior_anchor != terms.issue_date
    if has_stub and terms.stub_convention == StubConvention.NONE:
        raise ValueError(
            "issue_date must align with the regular maturity-anchored coupon schedule; stubs are unsupported"
        )

    unadjusted = terms.business_day_convention == BusinessDayConvention.UNADJUSTED

    def _pay_date(target: date) -> date:
        if unadjusted:
            return target
        return adjust_business_day(target, terms.business_day_convention, terms.holidays)

    periods: list[CouponPeriod] = []
    start_index = 0
    if not has_stub:
        first_end = reg_dates[0]
        periods.append(
            CouponPeriod(
                accrual_start=terms.issue_date,
                accrual_end=first_end,
                payment_date=_pay_date(first_end),
                ref_start=prior_anchor,
                ref_end=first_end,
                split_date=None,
                is_stub=False,
            )
        )
        start_index = 1
    elif terms.stub_convention == StubConvention.LONG_FIRST and len(reg_dates) >= 2:
        first_anchor = reg_dates[0]
        second_anchor = reg_dates[1]
        periods.append(
            CouponPeriod(
                accrual_start=terms.issue_date,
                accrual_end=second_anchor,
                payment_date=_pay_date(second_anchor),
                ref_start=prior_anchor,
                ref_end=first_anchor,
                split_date=first_anchor,
                is_stub=True,
            )
        )
        start_index = 2
    else:
        first_end = reg_dates[0]
        periods.append(
            CouponPeriod(
                accrual_start=terms.issue_date,
                accrual_end=first_end,
                payment_date=_pay_date(first_end),
                ref_start=prior_anchor,
                ref_end=first_end,
                split_date=None,
                is_stub=True,
            )
        )
        start_index = 1

    for idx in range(start_index, len(reg_dates)):
        accrual_start = reg_dates[idx - 1]
        accrual_end = reg_dates[idx]
        periods.append(
            CouponPeriod(
                accrual_start=accrual_start,
                accrual_end=accrual_end,
                payment_date=_pay_date(accrual_end),
                ref_start=accrual_start,
                ref_end=accrual_end,
                split_date=None,
                is_stub=False,
            )
        )

    return periods


def _backward_regular_dates(
    issue_date: date,
    maturity_date: date,
    frequency: int,
    end_of_month: bool | None,
) -> tuple[list[date], date]:
    validate_exact_date(issue_date, "issue_date")
    validate_exact_date(maturity_date, "maturity_date")
    if maturity_date <= issue_date:
        raise ValueError("maturity_date must follow issue_date")
    if isinstance(frequency, bool) or frequency not in (1, 2, 4, 12):
        raise ValueError("coupon_frequency must be 1, 2, 4, or 12")

    maturity_is_month_end = maturity_date.day == days_in_month(maturity_date.year, maturity_date.month)
    if end_of_month is not None:
        return _trace_backward_dates(issue_date, maturity_date, frequency, end_of_month)

    dates_eom, prior_eom = _trace_backward_dates(
        issue_date, maturity_date, frequency, maturity_is_month_end
    )
    if maturity_is_month_end and prior_eom != issue_date:
        dates_fixed, prior_fixed = _trace_backward_dates(issue_date, maturity_date, frequency, False)
        if prior_fixed == issue_date:
            return dates_fixed, prior_fixed
    return dates_eom, prior_eom


def _trace_backward_dates(
    issue_date: date,
    maturity_date: date,
    frequency: int,
    preserve_eom: bool,
) -> tuple[list[date], date]:
    months_per_coupon = 12 // frequency
    dates = [maturity_date]
    year, month = maturity_date.year, maturity_date.month

    while True:
        year, month = _move_month(year, month, -months_per_coupon)
        if year < 1:
            raise ValueError("Coupon schedule precedes valid Gregorian year range")
        day = days_in_month(year, month) if preserve_eom else min(maturity_date.day, days_in_month(year, month))
        prior_date = date(year, month, day)
        if prior_date <= issue_date:
            dates.reverse()
            return dates, prior_date
        dates.append(prior_date)


def _move_month(year: int, month: int, offset: int) -> tuple[int, int]:
    absolute_month = year * 12 + month - 1 + offset
    return absolute_month // 12, absolute_month % 12 + 1


def _step_business_day(target: date, step: int, holidays: frozenset[date]) -> date:
    cursor = target
    delta = timedelta(days=step)
    while cursor.weekday() >= 5 or cursor in holidays:
        cursor += delta
    return cursor
