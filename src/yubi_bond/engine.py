"""Bond valuation and a simple constant-elasticity demand curve."""

from datetime import date
from decimal import Decimal, localcontext

from .day_count import year_fraction
from .models import BondTerms, PricingResult
from .schedule import coupon_dates, has_regular_first_period

_PRICE_QUANTUM = Decimal("0.00000001")


def price_bond(terms: BondTerms, settlement_date: date, yield_rate: Decimal) -> PricingResult:
    """Price a fixed-rate bullet bond per unit face value, using nominal yield.

    Yield is a decimal annual rate compounded at the coupon frequency. Clean
    price equals dirty price less accrued interest. The result is expressed in
    the same currency units as ``face_value``.
    """
    if not terms.issue_date <= settlement_date < terms.maturity_date:
        raise ValueError("settlement_date must be on or after issue and before maturity")
    frequency = terms.coupon_frequency
    if not has_regular_first_period(terms.issue_date, terms.maturity_date, frequency):
        raise ValueError("issue_date must align with the regular maturity-anchored coupon schedule; stubs are unsupported")
    periodic_yield = yield_rate / Decimal(frequency)
    if periodic_yield <= Decimal(-1):
        raise ValueError("yield_rate must be greater than -coupon_frequency")

    dates = coupon_dates(terms.issue_date, terms.maturity_date, frequency)
    future_dates = [pay_date for pay_date in dates if pay_date > settlement_date]
    if not future_dates:
        raise ValueError("no future cash flows remain at settlement")

    previous_coupon = max((pay_date for pay_date in dates if pay_date <= settlement_date), default=terms.issue_date)
    next_coupon = future_dates[0]
    coupon_amount = terms.face_value * terms.annual_coupon_rate / Decimal(frequency)
    full_period = year_fraction(previous_coupon, next_coupon, terms.day_count)
    elapsed_period = year_fraction(previous_coupon, settlement_date, terms.day_count)
    elapsed_fraction = elapsed_period / full_period if full_period else Decimal(0)
    accrued = coupon_amount * elapsed_fraction

    with localcontext() as context:
        context.prec = 34
        dirty = Decimal(0)
        first_payment_fraction = Decimal(1) - elapsed_fraction
        for payment_index, pay_date in enumerate(future_dates):
            cashflow = coupon_amount
            if pay_date == terms.maturity_date:
                cashflow += terms.face_value
            # Discount in coupon periods. This keeps a par bond at par on a
            # coupon date while day count still governs the accrued fraction.
            periods = first_payment_fraction + Decimal(payment_index)
            discount = (Decimal(1) + periodic_yield) ** periods
            dirty += cashflow / discount

        accrued = accrued.quantize(_PRICE_QUANTUM)
        dirty = dirty.quantize(_PRICE_QUANTUM)
        clean = (dirty - accrued).quantize(_PRICE_QUANTUM)

    return PricingResult(settlement_date, clean, dirty, accrued, len(future_dates))


def demand_at_price(reference_quantity: Decimal, reference_price: Decimal,
                    observed_price: Decimal, elasticity: Decimal) -> Decimal:
    """Estimate quantity with Q = Q0 * (P/P0)^elasticity.

    This is a transparent scenario model, not an order book or a market impact
    model. A negative elasticity means demand falls as price rises.
    """
    if reference_quantity < 0:
        raise ValueError("reference_quantity cannot be negative")
    if reference_price <= 0 or observed_price <= 0:
        raise ValueError("prices must be positive")
    with localcontext() as context:
        context.prec = 34
        return reference_quantity * (observed_price / reference_price) ** elasticity
