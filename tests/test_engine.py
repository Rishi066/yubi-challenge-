"""Comprehensive unit, edge-case, financial-invariant, and concurrency tests."""

from datetime import date, datetime, timedelta
import decimal
from decimal import Decimal
import unittest

from yubi_bond import (
    BondTerms,
    BusinessDayConvention,
    DayCount,
    MarketQuote,
    StubConvention,
    adjust_business_day,
    cashflow_schedule,
    coupon_dates,
    demand_at_price,
    price_bond,
    price_market_quotes,
    risk_metrics,
    year_fraction,
    yield_to_maturity,
)
from yubi_bond.schedule import has_regular_first_period


class DayCountTests(unittest.TestCase):
    def test_actual_actual_isda_handles_leap_year_boundary(self):
        fraction = year_fraction(date(2023, 12, 31), date(2024, 1, 2), DayCount.ACT_ACT_ISDA)
        expected = Decimal(1) / Decimal(365) + Decimal(1) / Decimal(366)
        self.assertEqual(fraction, expected)

    def test_signed_antisymmetry_and_zero_interval(self):
        d1, d2 = date(2024, 1, 31), date(2024, 7, 31)
        for convention in DayCount:
            self.assertEqual(year_fraction(d1, d1, convention), Decimal("0"))
            self.assertEqual(
                year_fraction(d1, d2, convention),
                -year_fraction(d2, d1, convention),
            )

    def test_actual_actual_icma_uses_reference_period(self):
        fraction = year_fraction(
            date(2024, 1, 31),
            date(2024, 5, 15),
            DayCount.ACT_ACT_ICMA,
            ref_start=date(2024, 1, 31),
            ref_end=date(2024, 7, 31),
            frequency=2,
        )
        self.assertEqual(fraction, Decimal(105) / Decimal(2 * 182))

    def test_thirty_360_us_caps_month_end_and_handles_feb_eom(self):
        self.assertEqual(
            year_fraction(date(2024, 1, 31), date(2024, 2, 29), DayCount.THIRTY_360_US),
            Decimal(29) / Decimal(360),
        )
        self.assertEqual(
            year_fraction(date(2024, 2, 29), date(2024, 3, 31), DayCount.THIRTY_360_US),
            Decimal(30) / Decimal(360),
        )
        self.assertEqual(
            year_fraction(date(2024, 2, 29), date(2024, 8, 31), DayCount.THIRTY_360_US),
            Decimal(180) / Decimal(360),
        )
        self.assertEqual(
            year_fraction(date(2024, 2, 29), date(2025, 2, 28), DayCount.THIRTY_360_US),
            Decimal(360) / Decimal(360),
        )

    def test_thirty_e_360_reduces_31_independently(self):
        self.assertEqual(
            year_fraction(date(2024, 2, 29), date(2024, 3, 31), DayCount.THIRTY_E_360),
            Decimal(31) / Decimal(360),
        )
        self.assertEqual(
            year_fraction(date(2024, 1, 31), date(2024, 3, 31), DayCount.THIRTY_E_360),
            Decimal(60) / Decimal(360),
        )

    def test_invalid_day_count_raises_value_error(self):
        with self.assertRaises(ValueError):
            year_fraction(date(2024, 1, 1), date(2024, 7, 1), "INVALID")  # type: ignore[arg-type]


class ScheduleTests(unittest.TestCase):
    def test_month_end_dates_stay_at_month_end(self):
        dates = coupon_dates(date(2024, 1, 31), date(2025, 1, 31), 2)
        self.assertEqual(dates, [date(2024, 7, 31), date(2025, 1, 31)])

    def test_single_period_regular_bonds_are_supported_across_frequencies(self):
        configs = [
            (1, date(2024, 1, 31), date(2025, 1, 31)),
            (2, date(2024, 1, 31), date(2024, 7, 31)),
            (4, date(2024, 1, 31), date(2024, 4, 30)),
            (12, date(2024, 1, 31), date(2024, 2, 29)),
        ]
        for freq, issue, maturity in configs:
            self.assertTrue(has_regular_first_period(issue, maturity, freq))
            terms = BondTerms(Decimal("100"), Decimal("0.05"), freq, issue, maturity)
            res = price_bond(terms, issue, Decimal("0.05"))
            self.assertEqual(res.clean_price, Decimal("100.00000000"))
            self.assertEqual(res.cashflow_count, 1)

    def test_explicit_non_eom_preserves_28th_across_leap_year(self):
        terms = BondTerms(
            Decimal("100"),
            Decimal("0.05"),
            2,
            date(2024, 2, 28),
            date(2026, 2, 28),
            end_of_month=False,
        )
        flows = cashflow_schedule(terms)
        self.assertEqual(
            [flow.payment_date for flow in flows],
            [date(2024, 8, 28), date(2025, 2, 28), date(2025, 8, 28), date(2026, 2, 28)],
        )

    def test_business_day_modified_following_rolls_back_at_month_end(self):
        # 2024-08-31 is Saturday -> FOLLOWING is Sep 2 (next month), MODIFIED_FOLLOWING rolls back to Fri Aug 30
        self.assertEqual(
            adjust_business_day(date(2024, 8, 31), BusinessDayConvention.FOLLOWING),
            date(2024, 9, 2),
        )
        self.assertEqual(
            adjust_business_day(date(2024, 8, 31), BusinessDayConvention.MODIFIED_FOLLOWING),
            date(2024, 8, 30),
        )
        # Custom holiday on Friday Aug 30 pushes MODIFIED_FOLLOWING to Thursday Aug 29
        self.assertEqual(
            adjust_business_day(
                date(2024, 8, 31),
                BusinessDayConvention.MODIFIED_FOLLOWING,
                frozenset({date(2024, 8, 30)}),
            ),
            date(2024, 8, 29),
        )


class PricingInvariantTests(unittest.TestCase):
    def setUp(self):
        self.terms = BondTerms(
            Decimal("100"),
            Decimal("0.05"),
            2,
            date(2024, 1, 31),
            date(2026, 1, 31),
            DayCount.ACT_ACT_ISDA,
        )

    def test_par_coupon_bond_prices_at_exact_par_on_coupon_date(self):
        coupon_dates_by_freq = {
            1: date(2025, 1, 31),
            2: date(2024, 7, 31),
            4: date(2024, 7, 31),
            12: date(2024, 7, 31),
        }
        for freq, coupon_settle in coupon_dates_by_freq.items():
            for convention in DayCount:
                terms = BondTerms(
                    Decimal("100"),
                    Decimal("0.05"),
                    freq,
                    date(2024, 1, 31),
                    date(2026, 1, 31),
                    convention,
                )
                result = price_bond(terms, coupon_settle, Decimal("0.05"))
                self.assertEqual(result.clean_price, Decimal("100.00000000"))
                self.assertEqual(result.accrued_interest, Decimal("0.00000000"))

    def test_clean_plus_accrued_equals_dirty_across_full_coupon_period(self):
        for convention in DayCount:
            terms = BondTerms(
                Decimal("100"),
                Decimal("0.05"),
                2,
                date(2024, 1, 31),
                date(2026, 1, 31),
                convention,
            )
            for offset in range(182):
                settlement = date(2024, 1, 31) + timedelta(days=offset)
                result = price_bond(terms, settlement, Decimal("0.06"))
                self.assertEqual(result.clean_price + result.accrued_interest, result.dirty_price)

    def test_day_counts_produce_distinct_accrued_interest(self):
        settle = date(2024, 5, 15)  # 105 days into 182-day leap-year period
        accrued_by_conv = {}
        for conv in DayCount:
            t = BondTerms(
                Decimal("100"),
                Decimal("0.05"),
                2,
                date(2024, 1, 31),
                date(2026, 1, 31),
                conv,
            )
            accrued_by_conv[conv] = price_bond(t, settle, Decimal("0.0475")).accrued_interest

        self.assertEqual(accrued_by_conv[DayCount.ACT_360], Decimal("1.45833333"))
        self.assertEqual(accrued_by_conv[DayCount.ACT_365F], Decimal("1.43835616"))
        self.assertEqual(accrued_by_conv[DayCount.ACT_ACT_ISDA], Decimal("1.43442623"))
        self.assertEqual(accrued_by_conv[DayCount.ACT_ACT_ICMA], Decimal("1.44230769"))
        self.assertNotEqual(accrued_by_conv[DayCount.ACT_360], accrued_by_conv[DayCount.ACT_365F])

    def test_caller_decimal_context_does_not_affect_results(self):
        baseline_price = price_bond(self.terms, date(2024, 5, 15), Decimal("0.0475"))
        baseline_risk = risk_metrics(self.terms, date(2024, 5, 15), Decimal("0.0475"))
        baseline_ytm = yield_to_maturity(self.terms, date(2024, 5, 15), baseline_price.clean_price)

        with decimal.localcontext() as ctx:
            ctx.prec = 4
            ctx.rounding = decimal.ROUND_DOWN
            polluted_price = price_bond(self.terms, date(2024, 5, 15), Decimal("0.0475"))
            polluted_risk = risk_metrics(self.terms, date(2024, 5, 15), Decimal("0.0475"))
            polluted_ytm = yield_to_maturity(self.terms, date(2024, 5, 15), baseline_price.clean_price)

        self.assertEqual(baseline_price, polluted_price)
        self.assertEqual(baseline_risk, polluted_risk)
        self.assertEqual(baseline_ytm, polluted_ytm)

    def test_price_falls_when_yield_rises_and_exhibits_convexity(self):
        low = price_bond(self.terms, date(2024, 7, 31), Decimal("0.03")).clean_price
        mid = price_bond(self.terms, date(2024, 7, 31), Decimal("0.05")).clean_price
        high = price_bond(self.terms, date(2024, 7, 31), Decimal("0.07")).clean_price
        self.assertGreater(low, mid)
        self.assertGreater(mid, high)
        self.assertGreater((low + high) / Decimal(2), mid)

    def test_zero_coupon_zero_yield_and_negative_yield(self):
        zero_coupon = BondTerms(
            Decimal("100"), Decimal("0"), 2, date(2024, 1, 31), date(2026, 1, 31)
        )
        zc_res = price_bond(zero_coupon, date(2024, 7, 31), Decimal("0.05"))
        self.assertEqual(zc_res.accrued_interest, Decimal("0.00000000"))
        self.assertEqual(zc_res.clean_price, zc_res.dirty_price)

        zero_y = price_bond(self.terms, date(2024, 7, 31), Decimal("0"))
        self.assertEqual(zero_y.clean_price, Decimal("107.50000000"))

        neg_y = price_bond(self.terms, date(2024, 7, 31), Decimal("-0.02"))
        self.assertGreater(neg_y.clean_price, zero_y.clean_price)

    def test_short_and_long_first_stubs_maintain_invariants(self):
        short_stub = BondTerms(
            Decimal("100"),
            Decimal("0.06"),
            2,
            date(2024, 3, 15),
            date(2026, 1, 31),
            DayCount.ACT_ACT_ICMA,
            stub_convention=StubConvention.SHORT_FIRST,
        )
        short_flows = cashflow_schedule(short_stub)
        self.assertTrue(short_flows[0].is_stub)
        self.assertLess(short_flows[0].coupon, Decimal("3.00000000"))
        p_short = price_bond(short_stub, date(2024, 5, 1), Decimal("0.055"))
        self.assertEqual(p_short.clean_price + p_short.accrued_interest, p_short.dirty_price)

        long_stub = BondTerms(
            Decimal("100"),
            Decimal("0.06"),
            2,
            date(2024, 1, 15),
            date(2026, 1, 31),
            DayCount.ACT_ACT_ICMA,
            stub_convention=StubConvention.LONG_FIRST,
        )
        long_flows = cashflow_schedule(long_stub)
        self.assertTrue(long_flows[0].is_stub)
        self.assertGreater(long_flows[0].coupon, Decimal("3.00000000"))
        p_long_early = price_bond(long_stub, date(2024, 2, 10), Decimal("0.055"))
        p_long_late = price_bond(long_stub, date(2024, 5, 10), Decimal("0.055"))
        self.assertEqual(p_long_early.clean_price + p_long_early.accrued_interest, p_long_early.dirty_price)
        self.assertEqual(p_long_late.clean_price + p_long_late.accrued_interest, p_long_late.dirty_price)

    def test_ytm_roundtrip_and_risk_metrics_match_finite_differences(self):
        settle = date(2024, 5, 15)
        for target_y in (Decimal("-0.015"), Decimal("0"), Decimal("0.0475"), Decimal("0.12")):
            priced = price_bond(self.terms, settle, target_y)
            solved_y = yield_to_maturity(self.terms, settle, priced.clean_price)
            re_priced = price_bond(self.terms, settle, solved_y)
            self.assertLessEqual(abs(re_priced.clean_price - priced.clean_price), Decimal("0.00000001"))

        y = Decimal("0.0475")
        metrics = risk_metrics(self.terms, settle, y)
        h_dv01 = Decimal("0.0001")
        p_down_1bp = price_bond(self.terms, settle, y - h_dv01).dirty_price
        p_up_1bp = price_bond(self.terms, settle, y + h_dv01).dirty_price
        fd_dv01 = (p_down_1bp - p_up_1bp) / Decimal(2)

        h_conv = Decimal("0.001")
        p0 = price_bond(self.terms, settle, y).dirty_price
        p_down = price_bond(self.terms, settle, y - h_conv).dirty_price
        p_up = price_bond(self.terms, settle, y + h_conv).dirty_price
        fd_conv = (p_up - Decimal(2) * p0 + p_down) / (p0 * h_conv * h_conv)
        self.assertLess(abs(metrics.dv01 - fd_dv01), Decimal("0.000001"))
        self.assertLess(abs(metrics.convexity - fd_conv), Decimal("0.001"))

    def test_elasticity_moves_demand_and_unit_elasticity_preserves_revenue(self):
        lower_quantity = demand_at_price(Decimal("1000"), Decimal("100"), Decimal("110"), Decimal("-1"))
        self.assertLess(lower_quantity, Decimal("1000"))
        revenue_before = Decimal("100") * Decimal("1000")
        revenue_after = Decimal("110") * lower_quantity
        self.assertLess(abs(revenue_after - revenue_before), Decimal("0.00001"))


class ValidationAndConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.terms = BondTerms(
            Decimal("100"),
            Decimal("0.05"),
            2,
            date(2024, 1, 31),
            date(2026, 1, 31),
            DayCount.ACT_ACT_ISDA,
        )

    def test_invalid_settlement_is_rejected(self):
        with self.assertRaises(ValueError):
            price_bond(self.terms, date(2026, 1, 31), Decimal("0.05"))
        with self.assertRaises(ValueError):
            price_bond(self.terms, date(2024, 1, 30), Decimal("0.05"))

    def test_irregular_first_coupon_stub_is_rejected(self):
        stub_terms = BondTerms(
            Decimal("100"),
            Decimal("0.05"),
            2,
            date(2024, 1, 15),
            date(2026, 1, 31),
            DayCount.ACT_ACT_ISDA,
        )
        with self.assertRaisesRegex(ValueError, "stubs are unsupported"):
            price_bond(stub_terms, date(2024, 7, 31), Decimal("0.05"))

    def test_non_finite_or_wrong_type_inputs_are_rejected(self):
        for bad_dec in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
            with self.assertRaises(ValueError):
                BondTerms(bad_dec, Decimal("0.05"), 2, date(2024, 1, 31), date(2026, 1, 31))
            with self.assertRaises(ValueError):
                price_bond(self.terms, date(2024, 7, 31), bad_dec)
            with self.assertRaises(ValueError):
                demand_at_price(Decimal("1000"), Decimal("100"), Decimal("110"), bad_dec)

        with self.assertRaises(ValueError):
            BondTerms(Decimal("100"), Decimal("0.05"), True, date(2024, 1, 31), date(2026, 1, 31))  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            BondTerms(100.0, Decimal("0.05"), 2, date(2024, 1, 31), date(2026, 1, 31))  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            price_bond(self.terms, datetime(2024, 7, 31, 12, 0), Decimal("0.05"))
        with self.assertRaises(ValueError):
            price_bond(self.terms, date(2024, 7, 31), Decimal("-2"))

    def test_parallel_batch_execution_matches_sequential_exactly(self):
        quotes = [
            MarketQuote(
                instrument_id=f"BOND-{idx}",
                terms=BondTerms(
                    Decimal("100"),
                    Decimal("0.04") + Decimal(idx) * Decimal("0.0025"),
                    2,
                    date(2024, 1, 31),
                    date(2029, 1, 31),
                    DayCount.ACT_ACT_ICMA if idx % 2 == 0 else DayCount.THIRTY_360_US,
                ),
                settlement_date=date(2024, 5, 15) + timedelta(days=idx),
                yield_rate=Decimal("0.045") if idx % 2 == 0 else None,
                clean_price=Decimal("99.50") if idx % 2 == 1 else None,
                reference_quantity=Decimal("1000"),
                reference_price=Decimal("100"),
                elasticity=Decimal("-1.2"),
            )
            for idx in range(20)
        ]
        seq = price_market_quotes(quotes, workers=1)
        par = price_market_quotes(quotes, workers=4)
        self.assertEqual(seq, par)


if __name__ == "__main__":
    unittest.main()
