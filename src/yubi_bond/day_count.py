"""Day-count conventions for fixed-income accrual and discounting."""

from datetime import date
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext

from .models import DayCount, validate_exact_date

_DAY_COUNT_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)


def is_leap_year(year: int) -> bool:
    """Return True if ``year`` is a Gregorian leap year."""
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in_month(year: int, month: int) -> int:
    """Return the calendar number of days in ``(year, month)``."""
    if month == 2:
        return 29 if is_leap_year(year) else 28
    return 30 if month in (4, 6, 9, 11) else 31


def year_fraction(
    start: date,
    end: date,
    convention: DayCount,
    *,
    ref_start: date | None = None,
    ref_end: date | None = None,
    frequency: int | None = None,
) -> Decimal:
    """Return the signed year fraction between two dates under ``convention``."""
    validate_exact_date(start, "start")
    validate_exact_date(end, "end")
    try:
        resolved = DayCount(convention)
    except ValueError as exc:
        raise ValueError(f"Unsupported day-count convention: {convention!r}") from exc

    if start == end:
        return Decimal("0")

    with localcontext(_DAY_COUNT_CONTEXT):
        if end < start:
            return -year_fraction(
                end,
                start,
                resolved,
                ref_start=ref_start,
                ref_end=ref_end,
                frequency=frequency,
            )

        days = (end - start).days
        if resolved == DayCount.ACT_360:
            return Decimal(days) / Decimal(360)
        if resolved == DayCount.ACT_365F:
            return Decimal(days) / Decimal(365)
        if resolved == DayCount.THIRTY_360_US:
            return _thirty_360_us(start, end)
        if resolved == DayCount.THIRTY_E_360:
            return _thirty_e_360(start, end)
        if resolved == DayCount.ACT_ACT_ICMA:
            if ref_start is not None and ref_end is not None and frequency is not None:
                validate_exact_date(ref_start, "ref_start")
                validate_exact_date(ref_end, "ref_end")
                if ref_end <= ref_start:
                    raise ValueError("ref_end must follow ref_start")
                if frequency not in (1, 2, 4, 12):
                    raise ValueError("frequency must be 1, 2, 4, or 12")
                return Decimal(days) / Decimal(frequency * (ref_end - ref_start).days)
            return _act_act_isda(start, end)
        if resolved == DayCount.ACT_ACT_ISDA:
            return _act_act_isda(start, end)
        raise ValueError(f"Unsupported day-count convention: {convention!r}")


def _thirty_360_us(start: date, end: date) -> Decimal:
    d1, d2 = start.day, end.day
    start_feb_eom = start.month == 2 and d1 == days_in_month(start.year, 2)
    end_feb_eom = end.month == 2 and d2 == days_in_month(end.year, 2)
    if start_feb_eom and end_feb_eom:
        d2 = 30
    if start_feb_eom:
        d1 = 30
    if d2 == 31 and d1 >= 30:
        d2 = 30
    if d1 == 31:
        d1 = 30
    count = (end.year - start.year) * 360 + (end.month - start.month) * 30 + d2 - d1
    return Decimal(count) / Decimal(360)


def _thirty_e_360(start: date, end: date) -> Decimal:
    d1 = 30 if start.day == 31 else start.day
    d2 = 30 if end.day == 31 else end.day
    count = (end.year - start.year) * 360 + (end.month - start.month) * 30 + d2 - d1
    return Decimal(count) / Decimal(360)


def _act_act_isda(start: date, end: date) -> Decimal:
    total = Decimal(0)
    cursor = start
    while cursor < end:
        next_year = date(cursor.year + 1, 1, 1)
        boundary = min(end, next_year)
        denominator = 366 if is_leap_year(cursor.year) else 365
        total += Decimal((boundary - cursor).days) / Decimal(denominator)
        cursor = boundary
    return total
