"""Comprehensive unit, golden, edge-case, property, and concurrency tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import decimal
from decimal import Decimal
import io
import json
from pathlib import Path
import random
import tempfile
import unittest
from contextlib import redirect_stdout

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
    estimate_price_elasticity,
    load_market_quotes,
    price_bond,
    price_market_quotes,
    risk_metrics,
    year_fraction,
    yield_to_maturity,
)
from yubi_bond.__main__ import main as cli_main
from yubi_bond.day_count import days_in_month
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

    def test_non_eom_feb28_and_30th_schedules_infer_constant_day_across_leap_years(self):
        feb28_terms = BondTerms(
            Decimal("100"),
            Decimal("0.04"),
            2,
            date(2032, 2, 28),
            date(2033, 2, 28),
            DayCount.ACT_365F,
        )
        res = price_bond(feb28_terms, date(2032, 8, 28), Decimal("0.04"))
        self.assertEqual(res.clean_price, Decimal("100.00000000"))
        self.assertEqual(
            [f.payment_date for f in cashflow_schedule(feb28_terms)],
            [date(2032, 8, 28), date(2033, 2, 28)],
        )

        # Explicit end_of_month=True still enforces EOM strictly
        with self.assertRaisesRegex(ValueError, "stubs are unsupported"):
            price_bond(
                BondTerms(
                    Decimal("100"),
                    Decimal("0.04"),
                    2,
                    date(2032, 2, 28),
                    date(2033, 2, 28),
                    end_of_month=True,
                ),
                date(2032, 8, 28),
                Decimal("0.04"),
            )

        day30_terms = BondTerms(
            Decimal("100"),
            Decimal("0.05"),
            4,
            date(2024, 1, 30),
            date(2026, 4, 30),
        )
        day30_flows = cashflow_schedule(day30_terms)
        self.assertEqual(day30_flows[0].payment_date, date(2024, 4, 30))
        self.assertEqual(day30_flows[1].payment_date, date(2024, 7, 30))

    def test_settlement_between_period_end_and_adjusted_payment_date(self):
        # 2024-08-31 is Saturday -> FOLLOWING shifts payment date to Monday 2024-09-02
        terms = BondTerms(
            Decimal("100"),
            Decimal("0.05"),
            2,
            date(2024, 2, 29),
            date(2026, 2, 28),
            DayCount.ACT_ACT_ICMA,
            business_day_convention=BusinessDayConvention.FOLLOWING,
        )
        res = price_bond(terms, date(2024, 9, 1), Decimal("0.05"))
        self.assertEqual(res.accrued_interest, Decimal("2.50000000"))
        self.assertEqual(res.clean_price + res.accrued_interest, res.dirty_price)
        self.assertEqual(res.cashflow_count, 4)

    def test_business_day_modified_following_rolls_back_at_month_end(self):
        self.assertEqual(
            adjust_business_day(date(2024, 8, 31), BusinessDayConvention.FOLLOWING),
            date(2024, 9, 2),
        )
        self.assertEqual(
            adjust_business_day(date(2024, 8, 31), BusinessDayConvention.MODIFIED_FOLLOWING),
            date(2024, 8, 30),
        )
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

    def test_golden_us_treasury_street_convention_reference_values(self):
        # Reference US Treasury style example: 5.75% semiannual, ACT/ACT-ICMA,
        # issue 2016-11-15, maturity 2026-11-15, settle 2018-02-15, yield 6.00%
        # Period 2017-11-15 -> 2018-05-15 has 181 days; 2017-11-15 -> 2018-02-15 has 92 days (89 rem).
        # Exact Excel PRICE / Street formula: 98.30723983 clean, 1.46132597 accrued, 99.76856580 dirty.
        ust = BondTerms(
            Decimal("100"),
            Decimal("0.0575"),
            2,
            date(2016, 11, 15),
            date(2026, 11, 15),
            DayCount.ACT_ACT_ICMA,
        )
        res = price_bond(ust, date(2018, 2, 15), Decimal("0.06"))
        self.assertEqual(res.accrued_interest, Decimal("1.46132597"))
        self.assertEqual(res.clean_price, Decimal("98.30723983"))
        self.assertEqual(res.dirty_price, Decimal("99.76856580"))
        self.assertEqual(res.cashflow_count, 18)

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
        settle = date(2024, 5, 15)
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

    def test_ytm_roundtrip_extreme_prices_and_risk_metrics(self):
        settle = date(2024, 5, 15)
        for target_y in (
            Decimal("-1.95"),
            Decimal("-0.50"),
            Decimal("-0.015"),
            Decimal("0"),
            Decimal("0.0475"),
            Decimal("0.50"),
            Decimal("1.50"),
        ):
            priced = price_bond(self.terms, settle, target_y)
            solved_y = yield_to_maturity(self.terms, settle, priced.clean_price)
            re_priced = price_bond(self.terms, settle, solved_y)
            self.assertLessEqual(abs(re_priced.clean_price - priced.clean_price), Decimal("0.00000001"))

        with self.assertRaises(ValueError):
            yield_to_maturity(self.terms, settle, Decimal("-50"))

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

    def test_seeded_randomized_invariants_across_conventions(self):
        rng = random.Random(20261206)
        conventions = list(DayCount)
        frequencies = (1, 2, 4, 12)
        for _ in range(300):
            freq = rng.choice(frequencies)
            conv = rng.choice(conventions)
            stub = rng.choice((StubConvention.NONE, StubConvention.SHORT_FIRST, StubConvention.LONG_FIRST))
            bday = rng.choice((BusinessDayConvention.UNADJUSTED, BusinessDayConvention.MODIFIED_FOLLOWING))
            face = Decimal(rng.choice((100, 1000, 2500)))
            coupon = Decimal(rng.randint(0, 120)) / Decimal(1000)

            mat_year = rng.randint(2026, 2040)
            mat_month = rng.randint(1, 12)
            mat_day_choice = rng.choice((15, 28, 31))
            mat_eom = mat_day_choice == 31
            mat_day = days_in_month(mat_year, mat_month) if mat_eom else min(mat_day_choice, days_in_month(mat_year, mat_month))
            maturity = date(mat_year, mat_month, mat_day)

            months_back = (12 // freq) * rng.randint(2, 10)
            abs_m = maturity.year * 12 + maturity.month - 1 - months_back
            iss_y, iss_m = abs_m // 12, abs_m % 12 + 1
            iss_d = days_in_month(iss_y, iss_m) if mat_eom else min(mat_day_choice, days_in_month(iss_y, iss_m))
            issue = date(iss_y, iss_m, iss_d)
            if stub != StubConvention.NONE:
                issue = issue + timedelta(days=rng.randint(1, 20))
                if issue >= maturity:
                    continue

            terms = BondTerms(
                face_value=face,
                annual_coupon_rate=coupon,
                coupon_frequency=freq,
                issue_date=issue,
                maturity_date=maturity,
                day_count=conv,
                stub_convention=stub,
                business_day_convention=bday,
            )
            span = (maturity - issue).days
            if span <= 2:
                continue
            settle = issue + timedelta(days=rng.randint(0, span - 2))
            y1 = Decimal(rng.randint(-int(freq * 40), 250)) / Decimal(1000)
            y2 = y1 + Decimal("0.01")

            r1 = price_bond(terms, settle, y1)
            r2 = price_bond(terms, settle, y2)
            self.assertEqual(r1.clean_price + r1.accrued_interest, r1.dirty_price)
            self.assertGreater(r1.dirty_price, r2.dirty_price)

            solved_y = yield_to_maturity(terms, settle, r1.clean_price)
            round_trip = price_bond(terms, settle, solved_y)
            self.assertLessEqual(abs(round_trip.clean_price - r1.clean_price), Decimal("0.00000001"))

    def test_elasticity_estimation_and_demand_direction(self):
        true_e = Decimal("-1.45")
        obs = [
            (p, demand_at_price(Decimal("1000"), Decimal("100"), p, true_e))
            for p in (Decimal("95"), Decimal("100"), Decimal("105"), Decimal("112"))
        ]
        estimated = estimate_price_elasticity(obs)
        self.assertLess(abs(estimated - true_e), Decimal("0.000001"))

        lower_quantity = demand_at_price(Decimal("1000"), Decimal("100"), Decimal("110"), Decimal("-1"))
        self.assertLess(lower_quantity, Decimal("1000"))
        revenue_before = Decimal("100") * Decimal("1000")
        revenue_after = Decimal("110") * lower_quantity
        self.assertLess(abs(revenue_after - revenue_before), Decimal("0.00001"))

        with self.assertRaises(ValueError):
            estimate_price_elasticity([(Decimal("100"), Decimal("1000"))])
        with self.assertRaises(ValueError):
            estimate_price_elasticity([(Decimal("100"), Decimal("1000")), (Decimal("100"), Decimal("900"))])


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

    def test_concurrent_context_isolation_under_thread_contention(self):
        expected = price_bond(self.terms, date(2024, 5, 15), Decimal("0.0475"))

        def worker(idx: int):
            if idx % 2 == 0:
                decimal.getcontext().prec = 4
                decimal.getcontext().rounding = decimal.ROUND_DOWN
            return price_bond(self.terms, date(2024, 5, 15), Decimal("0.0475"))

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(worker, range(64)))
        self.assertTrue(all(item == expected for item in results))

    def test_cli_accepts_json_and_csv_market_data_inputs(self):
        sample_json = Path(__file__).resolve().parent.parent / "data" / "sample_quotes.json"
        quotes = load_market_quotes(sample_json)
        self.assertEqual(len(quotes), 4)

        stdout = io.StringIO()
        with redirect_stdout(stdout):
            cli_main(["--input", str(sample_json), "--workers", "2"])
        parsed = json.loads(stdout.getvalue())
        self.assertEqual(parsed["quote_count"], 4)
        self.assertEqual(parsed["valuations"][1]["clean_price"], "99.25000000")

        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "quotes.csv"
            csv_path.write_text(
                "instrument_id,face_value,annual_coupon_rate,coupon_frequency,issue_date,maturity_date,"
                "settlement_date,day_count,stub_convention,business_day_convention,holidays,yield_rate,clean_price\n"
                "CSV-1,100,0.05,2,2024-01-31,2029-01-31,2024-07-31,ACT/ACT-ISDA,NONE,UNADJUSTED,,0.0475,\n",
                encoding="utf-8",
            )
            csv_out = io.StringIO()
            with redirect_stdout(csv_out):
                cli_main(["--input", str(csv_path)])
            csv_parsed = json.loads(csv_out.getvalue())
            self.assertEqual(csv_parsed["valuations"][0]["clean_price"], "101.00225962")


if __name__ == "__main__":
    unittest.main()
