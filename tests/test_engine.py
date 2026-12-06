"""Unit and invariant checks for the pricing core."""

import unittest
from datetime import date
from decimal import Decimal

from yubi_bond import BondTerms, DayCount, price_bond
from yubi_bond.day_count import year_fraction
from yubi_bond.engine import demand_at_price
from yubi_bond.schedule import coupon_dates


class DayCountTests(unittest.TestCase):
    def test_actual_actual_isda_handles_leap_year_boundary(self):
        fraction = year_fraction(date(2023, 12, 31), date(2024, 1, 2), DayCount.ACT_ACT_ISDA)
        expected = Decimal(1) / Decimal(365) + Decimal(1) / Decimal(366)
        self.assertEqual(fraction, expected)

    def test_thirty_360_us_caps_month_end(self):
        self.assertEqual(
            year_fraction(date(2024, 1, 31), date(2024, 2, 29), DayCount.THIRTY_360_US),
            Decimal(29) / Decimal(360),
        )


class ScheduleTests(unittest.TestCase):
    def test_month_end_dates_stay_at_month_end(self):
        dates = coupon_dates(date(2024, 1, 31), date(2025, 1, 31), 2)
        self.assertEqual(dates, [date(2024, 7, 31), date(2025, 1, 31)])


class PricingTests(unittest.TestCase):
    def setUp(self):
        self.terms = BondTerms(
            Decimal("100"), Decimal("0.05"), 2,
            date(2024, 1, 31), date(2026, 1, 31), DayCount.ACT_ACT_ISDA,
        )

    def test_par_coupon_bond_prices_near_par_on_coupon_date(self):
        result = price_bond(self.terms, date(2024, 7, 31), Decimal("0.05"))
        self.assertLess(abs(result.clean_price - Decimal("100")), Decimal("0.01"))
        self.assertEqual(result.accrued_interest, Decimal("0E-8"))

    def test_clean_plus_accrued_equals_dirty(self):
        result = price_bond(self.terms, date(2024, 9, 15), Decimal("0.06"))
        self.assertEqual(result.clean_price + result.accrued_interest, result.dirty_price)

    def test_price_falls_when_yield_rises(self):
        low = price_bond(self.terms, date(2024, 7, 31), Decimal("0.03"))
        high = price_bond(self.terms, date(2024, 7, 31), Decimal("0.07"))
        self.assertGreater(low.clean_price, high.clean_price)

    def test_invalid_settlement_is_rejected(self):
        with self.assertRaises(ValueError):
            price_bond(self.terms, date(2026, 1, 31), Decimal("0.05"))

    def test_irregular_first_coupon_stub_is_rejected(self):
        stub_terms = BondTerms(
            Decimal("100"), Decimal("0.05"), 2,
            date(2024, 1, 15), date(2026, 1, 31), DayCount.ACT_ACT_ISDA,
        )
        with self.assertRaisesRegex(ValueError, "stubs are unsupported"):
            price_bond(stub_terms, date(2024, 7, 31), Decimal("0.05"))

    def test_elasticity_moves_demand_in_expected_direction(self):
        lower_quantity = demand_at_price(Decimal("1000"), Decimal("100"), Decimal("110"), Decimal("-1"))
        self.assertLess(lower_quantity, Decimal("1000"))


if __name__ == "__main__":
    unittest.main()
