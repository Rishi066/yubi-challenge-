"""Calendar-month coupon schedule generation."""

from datetime import date


def coupon_dates(issue_date: date, maturity_date: date, frequency: int) -> list[date]:
    """Build regular coupon dates backward from maturity, including maturity."""
    months_per_coupon = 12 // frequency
    maturity_is_month_end = maturity_date.day == _days_in_month(maturity_date.year, maturity_date.month)
    dates = [maturity_date]
    year, month = maturity_date.year, maturity_date.month

    while True:
        year, month = _move_month(year, month, -months_per_coupon)
        day = _days_in_month(year, month) if maturity_is_month_end else min(maturity_date.day, _days_in_month(year, month))
        prior_date = date(year, month, day)
        if prior_date <= issue_date:
            break
        dates.append(prior_date)

    dates.reverse()
    return dates


def has_regular_first_period(issue_date: date, maturity_date: date, frequency: int) -> bool:
    """Check that issue date sits exactly on the maturity-anchored schedule."""
    months_per_coupon = 12 // frequency
    maturity_is_month_end = maturity_date.day == _days_in_month(maturity_date.year, maturity_date.month)
    first_coupon = coupon_dates(issue_date, maturity_date, frequency)[0]
    prior_year, prior_month = _move_month(first_coupon.year, first_coupon.month, -months_per_coupon)
    prior_day = _days_in_month(prior_year, prior_month) if maturity_is_month_end else min(
        maturity_date.day, _days_in_month(prior_year, prior_month)
    )
    return date(prior_year, prior_month, prior_day) == issue_date and first_coupon < maturity_date


def _move_month(year: int, month: int, offset: int) -> tuple[int, int]:
    absolute_month = year * 12 + month - 1 + offset
    return absolute_month // 12, absolute_month % 12 + 1


def _days_in_month(year: int, month: int) -> int:
    if month == 2:
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return 29 if leap else 28
    return 30 if month in (4, 6, 9, 11) else 31
