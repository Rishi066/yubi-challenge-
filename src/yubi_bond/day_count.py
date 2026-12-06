"""Day-count fractions used by coupon accrual and discounting."""

from datetime import date
from decimal import Decimal

from .models import DayCount


def year_fraction(start: date, end: date, convention: DayCount) -> Decimal:
    """Return the signed year fraction between two dates."""
    if start == end:
        return Decimal("0")
    if end < start:
        return -year_fraction(end, start, convention)

    days = (end - start).days
    if convention == DayCount.ACT_360:
        return Decimal(days) / Decimal(360)
    if convention == DayCount.ACT_365F:
        return Decimal(days) / Decimal(365)
    if convention == DayCount.THIRTY_360_US:
        d1, d2 = start.day, end.day
        if d1 == 31:
            d1 = 30
        if d2 == 31 and d1 == 30:
            d2 = 30
        count = (end.year - start.year) * 360 + (end.month - start.month) * 30 + d2 - d1
        return Decimal(count) / Decimal(360)

    # ACT/ACT ISDA splits the interval at calendar-year boundaries, so leap
    # days use a 366-day denominator only in their own calendar year.
    total = Decimal(0)
    cursor = start
    while cursor < end:
        next_year = date(cursor.year + 1, 1, 1)
        boundary = min(end, next_year)
        denominator = 366 if _is_leap_year(cursor.year) else 365
        total += Decimal((boundary - cursor).days) / Decimal(denominator)
        cursor = boundary
    return total


def _is_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
