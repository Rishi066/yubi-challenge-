"""Deterministic high-throughput bond pricing, risk analytics, YTM solver, and demand curve."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from typing import Iterable

from .day_count import year_fraction
from .models import (
    BondTerms,
    CashFlow,
    DayCount,
    MarketQuote,
    PRICE_QUANTUM,
    PricingResult,
    QuoteValuation,
    RiskMetrics,
    YIELD_QUANTUM,
    calculation_context,
    validate_exact_date,
    validate_finite_decimal,
)
from .schedule import CouponPeriod, build_coupon_periods

_SMALL_YIELD_THRESHOLD = Decimal("1e-8")
_BPS = Decimal("0.0001")


def cashflow_schedule(terms: BondTerms, settlement_date: date | None = None) -> list[CashFlow]:
    """Build explicit dated cash flows from issue (or strictly after ``settlement_date``)."""
    periods = build_coupon_periods(terms)
    if settlement_date is not None:
        validate_exact_date(settlement_date, "settlement_date")
        if not terms.issue_date <= settlement_date < terms.maturity_date:
            raise ValueError("settlement_date must be on or after issue and before maturity")
        periods = [period for period in periods if period.payment_date > settlement_date]

    with calculation_context():
        schedule: list[CashFlow] = []
        last_index = len(periods) - 1
        for idx, period in enumerate(periods):
            coupon = _period_coupon(terms, period).quantize(PRICE_QUANTUM)
            principal = terms.face_value.quantize(PRICE_QUANTUM) if idx == last_index else Decimal("0.00000000")
            total = (coupon + principal).quantize(PRICE_QUANTUM)
            schedule.append(
                CashFlow(
                    payment_date=period.payment_date,
                    accrual_start=period.accrual_start,
                    accrual_end=period.accrual_end,
                    coupon=coupon,
                    principal=principal,
                    total=total,
                    is_stub=period.is_stub,
                )
            )
        return schedule


def price_bond(terms: BondTerms, settlement_date: date, yield_rate: Decimal) -> PricingResult:
    """Price a fixed-rate bullet bond deterministically using nominal annual yield.

    Yield is a decimal annual rate compounded at ``terms.coupon_frequency``.
    All intermediate calculations run inside an isolated 34-digit Decimal context.
    """
    validate_exact_date(settlement_date, "settlement_date")
    validate_finite_decimal(yield_rate, "yield_rate")
    if not terms.issue_date <= settlement_date < terms.maturity_date:
        raise ValueError("settlement_date must be on or after issue and before maturity")

    periods = build_coupon_periods(terms)
    future_periods = [period for period in periods if period.payment_date > settlement_date]
    if not future_periods:
        raise ValueError("no future cash flows remain at settlement")

    with calculation_context():
        frequency = Decimal(terms.coupon_frequency)
        periodic_yield = yield_rate / frequency
        if periodic_yield <= Decimal(-1):
            raise ValueError("yield_rate must be greater than -coupon_frequency")

        accrued_raw, first_fraction = _accrual_and_first_fraction(
            terms, future_periods[0], settlement_date
        )
        dirty_raw = _dirty_price_raw(terms, future_periods, first_fraction, periodic_yield)

        accrued = accrued_raw.quantize(PRICE_QUANTUM)
        dirty = dirty_raw.quantize(PRICE_QUANTUM)
        clean = (dirty - accrued).quantize(PRICE_QUANTUM)

    return PricingResult(settlement_date, clean, dirty, accrued, len(future_periods))


def risk_metrics(terms: BondTerms, settlement_date: date, yield_rate: Decimal) -> RiskMetrics:
    """Compute Macaulay duration, modified duration, convexity, and DV01 at ``yield_rate``."""
    validate_exact_date(settlement_date, "settlement_date")
    validate_finite_decimal(yield_rate, "yield_rate")
    if not terms.issue_date <= settlement_date < terms.maturity_date:
        raise ValueError("settlement_date must be on or after issue and before maturity")

    periods = build_coupon_periods(terms)
    future_periods = [period for period in periods if period.payment_date > settlement_date]
    if not future_periods:
        raise ValueError("no future cash flows remain at settlement")

    with calculation_context():
        freq_dec = Decimal(terms.coupon_frequency)
        periodic_yield = yield_rate / freq_dec
        if periodic_yield <= Decimal(-1):
            raise ValueError("yield_rate must be greater than -coupon_frequency")

        _, first_fraction = _accrual_and_first_fraction(terms, future_periods[0], settlement_date)
        base = Decimal(1) + periodic_yield
        inv_freq = Decimal(1) / freq_dec

        first_coupon = _period_coupon(terms, future_periods[0])
        regular_coupon = terms.face_value * terms.annual_coupon_rate / freq_dec

        df = Decimal(1) if first_fraction == 0 else (Decimal(1) / base if first_fraction == 1 else base ** (-first_fraction))
        dirty = Decimal(0)
        weighted_t = Decimal(0)
        weighted_t_conv = Decimal(0)
        last_idx = len(future_periods) - 1

        for idx in range(len(future_periods)):
            cf = first_coupon if idx == 0 else regular_coupon
            if idx == last_idx:
                cf += terms.face_value
            pv = cf * df
            t_years = (first_fraction + Decimal(idx)) * inv_freq
            dirty += pv
            weighted_t += t_years * pv
            weighted_t_conv += t_years * (t_years + inv_freq) * pv
            df /= base

        macaulay = weighted_t / dirty
        modified = macaulay / base
        convexity = weighted_t_conv / (dirty * base * base)

        if (yield_rate - _BPS) / freq_dec > Decimal(-1):
            dirty_down = _dirty_price_raw(terms, future_periods, first_fraction, (yield_rate - _BPS) / freq_dec)
            dirty_up = _dirty_price_raw(terms, future_periods, first_fraction, (yield_rate + _BPS) / freq_dec)
            dv01 = (dirty_down - dirty_up) / Decimal(2)
        else:
            dv01 = dirty * modified * _BPS

        return RiskMetrics(
            macaulay_duration=macaulay.quantize(PRICE_QUANTUM),
            modified_duration=modified.quantize(PRICE_QUANTUM),
            convexity=convexity.quantize(PRICE_QUANTUM),
            dv01=dv01.quantize(PRICE_QUANTUM),
        )


def yield_to_maturity(terms: BondTerms, settlement_date: date, clean_price: Decimal) -> Decimal:
    """Solve nominal annual yield-to-maturity from a market ``clean_price``."""
    validate_exact_date(settlement_date, "settlement_date")
    validate_finite_decimal(clean_price, "clean_price")
    if not terms.issue_date <= settlement_date < terms.maturity_date:
        raise ValueError("settlement_date must be on or after issue and before maturity")

    periods = build_coupon_periods(terms)
    future_periods = [period for period in periods if period.payment_date > settlement_date]
    if not future_periods:
        raise ValueError("no future cash flows remain at settlement")

    with calculation_context():
        accrued_raw, first_fraction = _accrual_and_first_fraction(
            terms, future_periods[0], settlement_date
        )
        dirty_target = clean_price + accrued_raw.quantize(PRICE_QUANTUM)
        if dirty_target <= 0:
            raise ValueError("target dirty price must be positive")
        if len(future_periods) == 1 and first_fraction == 0:
            raise ValueError("yield is undefined when zero compounding time remains")

        freq_dec = Decimal(terms.coupon_frequency)
        min_yield = -freq_dec

        def eval_diff_and_deriv(y: Decimal) -> tuple[Decimal, Decimal]:
            r = y / freq_dec
            base = Decimal(1) + r
            dirty_val = _dirty_price_raw(terms, future_periods, first_fraction, r)
            first_coupon = _period_coupon(terms, future_periods[0])
            regular_coupon = terms.face_value * terms.annual_coupon_rate / freq_dec
            inv_freq = Decimal(1) / freq_dec
            df = Decimal(1) if first_fraction == 0 else (Decimal(1) / base if first_fraction == 1 else base ** (-first_fraction))
            d_dirty_dy = Decimal(0)
            last_idx = len(future_periods) - 1
            for idx in range(len(future_periods)):
                cf = first_coupon if idx == 0 else regular_coupon
                if idx == last_idx:
                    cf += terms.face_value
                t_years = (first_fraction + Decimal(idx)) * inv_freq
                d_dirty_dy -= t_years * cf * df / base
                df /= base
            return dirty_val - dirty_target, d_dirty_dy

        # Bracket root inside (-coupon_frequency, +inf)
        lo = Decimal(0)
        f_lo, _ = eval_diff_and_deriv(lo)
        if f_lo < 0:
            # Target dirty price exceeds undiscounted sum -> yield is negative
            hi = lo
            step = Decimal("0.5")
            for _ in range(60):
                candidate = min_yield * (Decimal(1) - step)
                f_cand, _ = eval_diff_and_deriv(candidate)
                if f_cand >= 0:
                    lo = candidate
                    f_lo = f_cand
                    break
                hi = candidate
                step *= Decimal("0.5")
            else:
                raise ValueError("clean_price implies yield at or below -coupon_frequency")
        else:
            hi = max(terms.annual_coupon_rate, Decimal("0.10"))
            for _ in range(60):
                f_hi, _ = eval_diff_and_deriv(hi)
                if f_hi <= 0:
                    break
                lo = hi
                f_lo = f_hi
                hi *= Decimal(2)
            else:
                raise ValueError("unable to bracket yield_to_maturity for given clean_price")

        if f_lo == 0:
            return lo.quantize(YIELD_QUANTUM)

        guess = (lo + hi) / Decimal(2)
        for _ in range(100):
            f_val, df_val = eval_diff_and_deriv(guess)
            if abs(f_val) <= Decimal("1e-15") or abs(hi - lo) <= Decimal("1e-16"):
                return guess.quantize(YIELD_QUANTUM)
            if f_val > 0:
                lo = guess
            else:
                hi = guess

            next_guess = guess - f_val / df_val if df_val != 0 else (lo + hi) / Decimal(2)
            if not (lo < next_guess < hi):
                next_guess = (lo + hi) / Decimal(2)
            guess = next_guess

        return guess.quantize(YIELD_QUANTUM)


def demand_at_price(
    reference_quantity: Decimal,
    reference_price: Decimal,
    observed_price: Decimal,
    elasticity: Decimal,
) -> Decimal:
    """Estimate quantity with Q = Q0 * (P/P0)^elasticity.

    This is a transparent scenario model, not an order book or a market impact
    model. A negative elasticity means demand falls as price rises.
    """
    validate_finite_decimal(reference_quantity, "reference_quantity")
    validate_finite_decimal(reference_price, "reference_price")
    validate_finite_decimal(observed_price, "observed_price")
    validate_finite_decimal(elasticity, "elasticity")
    if reference_quantity < 0:
        raise ValueError("reference_quantity cannot be negative")
    if reference_price <= 0 or observed_price <= 0:
        raise ValueError("prices must be positive")
    with calculation_context():
        return (reference_quantity * (observed_price / reference_price) ** elasticity).quantize(
            PRICE_QUANTUM
        )


def estimate_price_elasticity(observations: Iterable[tuple[Decimal, Decimal]]) -> Decimal:
    """Estimate constant price elasticity via log-log OLS over ``(price, quantity)`` pairs."""
    pairs = list(observations)
    if len(pairs) < 2:
        raise ValueError("at least two (price, quantity) observations are required")
    for price, quantity in pairs:
        validate_finite_decimal(price, "price")
        validate_finite_decimal(quantity, "quantity")
        if price <= 0 or quantity <= 0:
            raise ValueError("observed prices and quantities must be positive")

    with calculation_context():
        xs = [price.ln() for price, _ in pairs]
        ys = [quantity.ln() for _, quantity in pairs]
        n = Decimal(len(pairs))
        mean_x = sum(xs) / n
        mean_y = sum(ys) / n
        denom = sum((x - mean_x) * (x - mean_x) for x in xs)
        if denom == 0:
            raise ValueError("observations must contain at least two distinct prices")
        numer = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
        return (numer / denom).quantize(PRICE_QUANTUM)


def price_market_quotes(quotes: Iterable[MarketQuote], *, workers: int = 1) -> list[QuoteValuation]:
    """Deterministically evaluate a sequence of yield- or price-quoted market quotes."""
    if isinstance(workers, bool) or workers < 1:
        raise ValueError("workers must be a positive integer")
    quote_list = list(quotes)
    if workers == 1 or len(quote_list) <= 1:
        return [_evaluate_quote(quote) for quote in quote_list]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_evaluate_quote, quote_list))


def _evaluate_quote(quote: MarketQuote) -> QuoteValuation:
    resolved_yield = (
        quote.yield_rate
        if quote.yield_rate is not None
        else yield_to_maturity(quote.terms, quote.settlement_date, quote.clean_price)  # type: ignore[arg-type]
    )
    pricing = price_bond(quote.terms, quote.settlement_date, resolved_yield)
    risk = risk_metrics(quote.terms, quote.settlement_date, resolved_yield)
    demand: Decimal | None = None
    if (
        quote.reference_quantity is not None
        and quote.reference_price is not None
        and quote.elasticity is not None
    ):
        demand = demand_at_price(
            quote.reference_quantity,
            quote.reference_price,
            pricing.clean_price,
            quote.elasticity,
        )
    return QuoteValuation(
        instrument_id=quote.instrument_id,
        pricing=pricing,
        yield_rate=resolved_yield.quantize(YIELD_QUANTUM),
        risk=risk,
        elasticity_demand=demand,
    )


def _period_coupon(terms: BondTerms, period: CouponPeriod) -> Decimal:
    coupon_amount = terms.face_value * terms.annual_coupon_rate / Decimal(terms.coupon_frequency)
    if not period.is_stub:
        return coupon_amount

    if period.split_date is None:
        if terms.day_count == DayCount.ACT_ACT_ICMA:
            ref_days = (period.ref_end - period.ref_start).days
            stub_days = (period.accrual_end - period.accrual_start).days
            return coupon_amount * Decimal(stub_days) / Decimal(ref_days)
        return terms.face_value * terms.annual_coupon_rate * year_fraction(
            period.accrual_start, period.accrual_end, terms.day_count
        )

    split = period.split_date
    if terms.day_count == DayCount.ACT_ACT_ICMA:
        ref_days = (period.ref_end - period.ref_start).days
        stub_days = (split - period.accrual_start).days
        return coupon_amount * (Decimal(stub_days) / Decimal(ref_days) + Decimal(1))

    return terms.face_value * terms.annual_coupon_rate * (
        year_fraction(period.accrual_start, split, terms.day_count)
        + year_fraction(split, period.accrual_end, terms.day_count)
    )


def _accrual_and_first_fraction(
    terms: BondTerms, period: CouponPeriod, settlement_date: date
) -> tuple[Decimal, Decimal]:
    coupon_amount = terms.face_value * terms.annual_coupon_rate / Decimal(terms.coupon_frequency)
    effective_settle = min(settlement_date, period.accrual_end)

    if period.split_date is None:
        if terms.day_count == DayCount.ACT_ACT_ICMA:
            ref_days = Decimal((period.ref_end - period.ref_start).days)
            elapsed_days = Decimal(max(0, (effective_settle - period.accrual_start).days))
            rem_days = Decimal(max(0, (period.accrual_end - effective_settle).days))
            accrued = coupon_amount * elapsed_days / ref_days
            first_fraction = rem_days / ref_days
            return accrued, first_fraction

        accrued = (
            terms.face_value
            * terms.annual_coupon_rate
            * year_fraction(period.accrual_start, effective_settle, terms.day_count)
            if effective_settle > period.accrual_start
            else Decimal(0)
        )
        if effective_settle <= period.accrual_start and not period.is_stub:
            return accrued, Decimal(1)
        full_ref = year_fraction(period.ref_start, period.ref_end, terms.day_count)
        rem = year_fraction(effective_settle, period.accrual_end, terms.day_count)
        first_fraction = (
            min(Decimal(1), max(Decimal(0), rem / full_ref)) if full_ref > 0 else Decimal(0)
        )
        return accrued, first_fraction

    split = period.split_date
    if terms.day_count == DayCount.ACT_ACT_ICMA:
        stub_denom = Decimal((period.ref_end - period.ref_start).days)
        reg_denom = Decimal((period.accrual_end - split).days)
        if effective_settle <= split:
            elapsed = Decimal(max(0, (effective_settle - period.accrual_start).days))
            rem = Decimal(max(0, (split - effective_settle).days))
            return coupon_amount * elapsed / stub_denom, (rem / stub_denom) + Decimal(1)
        stub_part = Decimal((split - period.accrual_start).days) / stub_denom
        reg_elapsed = Decimal((effective_settle - split).days) / reg_denom
        reg_rem = Decimal(max(0, (period.accrual_end - effective_settle).days)) / reg_denom
        return coupon_amount * (stub_part + reg_elapsed), reg_rem

    if effective_settle <= split:
        accrued = (
            terms.face_value
            * terms.annual_coupon_rate
            * year_fraction(period.accrual_start, effective_settle, terms.day_count)
            if effective_settle > period.accrual_start
            else Decimal(0)
        )
        stub_full = year_fraction(period.ref_start, period.ref_end, terms.day_count)
        stub_rem = year_fraction(effective_settle, split, terms.day_count)
        rem_part = min(Decimal(1), max(Decimal(0), stub_rem / stub_full)) if stub_full > 0 else Decimal(0)
        return accrued, rem_part + Decimal(1)

    accrued = terms.face_value * terms.annual_coupon_rate * (
        year_fraction(period.accrual_start, split, terms.day_count)
        + year_fraction(split, effective_settle, terms.day_count)
    )
    reg_full = year_fraction(split, period.accrual_end, terms.day_count)
    reg_rem = year_fraction(effective_settle, period.accrual_end, terms.day_count)
    first_fraction = min(Decimal(1), max(Decimal(0), reg_rem / reg_full)) if reg_full > 0 else Decimal(0)
    return accrued, first_fraction


def _dirty_price_raw(
    terms: BondTerms,
    future_periods: list[CouponPeriod],
    first_fraction: Decimal,
    periodic_yield: Decimal,
) -> Decimal:
    count = len(future_periods)
    first_coupon = _period_coupon(terms, future_periods[0])
    regular_coupon = terms.face_value * terms.annual_coupon_rate / Decimal(terms.coupon_frequency)

    if count == 1:
        pv_at_first = first_coupon + terms.face_value
    elif periodic_yield == 0:
        pv_at_first = first_coupon + regular_coupon * Decimal(count - 1) + terms.face_value
    else:
        tail_pv = _bullet_tail_pv(regular_coupon, terms.face_value, count - 1, periodic_yield)
        pv_at_first = first_coupon + tail_pv / (Decimal(1) + periodic_yield)

    if periodic_yield == 0 or first_fraction == 0:
        return pv_at_first
    base = Decimal(1) + periodic_yield
    if first_fraction == 1:
        return pv_at_first / base
    return pv_at_first / (base ** first_fraction)


def _bullet_tail_pv(
    coupon: Decimal, face_value: Decimal, periods: int, periodic_yield: Decimal
) -> Decimal:
    """Discount ``periods`` remaining coupons plus ``face_value`` back to the first tail payment."""
    base = Decimal(1) + periodic_yield
    if abs(periodic_yield) < _SMALL_YIELD_THRESHOLD:
        total = face_value + coupon
        for _ in range(periods - 1):
            total = total / base + coupon
        return total

    inv_base_n = base ** (-periods)
    inv_base_last = inv_base_n * base
    annuity_factor = (base / periodic_yield) * (Decimal(1) - inv_base_n)
    return coupon * annuity_factor + face_value * inv_base_last
