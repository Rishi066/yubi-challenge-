"""JSON and CSV market-data loaders for out-of-sample bond valuation."""

import csv
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

from .engine import estimate_price_elasticity
from .models import (
    BondTerms,
    BusinessDayConvention,
    DayCount,
    MarketQuote,
    StubConvention,
)


def load_market_quotes(path: str | Path) -> list[MarketQuote]:
    """Load ``MarketQuote`` records from a ``.json`` or ``.csv`` file."""
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix == ".json":
        payload = json.loads(source.read_text(encoding="utf-8"))
        rows = payload["quotes"] if isinstance(payload, dict) and "quotes" in payload else payload
        if not isinstance(rows, list):
            raise ValueError("JSON input must be a list of quote objects or {'quotes': [...]}")
        return [_quote_from_mapping(row, idx) for idx, row in enumerate(rows)]
    if suffix == ".csv":
        with source.open(encoding="utf-8", newline="") as handle:
            return [_quote_from_mapping(row, idx) for idx, row in enumerate(csv.DictReader(handle))]
    raise ValueError(f"Unsupported input format {suffix!r}; expected .json or .csv")


def _quote_from_mapping(row: dict[str, Any], index: int) -> MarketQuote:
    instrument_id = str(row.get("instrument_id") or f"ROW-{index + 1}")
    holidays_raw = row.get("holidays") or []
    if isinstance(holidays_raw, str):
        holiday_items = [item.strip() for item in holidays_raw.split(";") if item.strip()]
    else:
        holiday_items = [str(item) for item in holidays_raw]

    eom_raw = row.get("end_of_month")
    end_of_month: bool | None
    if eom_raw in (None, "", "null"):
        end_of_month = None
    elif isinstance(eom_raw, bool):
        end_of_month = eom_raw
    else:
        lowered = str(eom_raw).strip().lower()
        if lowered not in ("true", "false"):
            raise ValueError(f"Invalid end_of_month value: {eom_raw!r}")
        end_of_month = lowered == "true"

    terms = BondTerms(
        face_value=Decimal(str(row["face_value"])),
        annual_coupon_rate=Decimal(str(row["annual_coupon_rate"])),
        coupon_frequency=int(row["coupon_frequency"]),
        issue_date=date.fromisoformat(str(row["issue_date"])),
        maturity_date=date.fromisoformat(str(row["maturity_date"])),
        day_count=DayCount(str(row.get("day_count") or DayCount.ACT_ACT_ISDA.value)),
        stub_convention=StubConvention(str(row.get("stub_convention") or StubConvention.NONE.value)),
        business_day_convention=BusinessDayConvention(
            str(row.get("business_day_convention") or BusinessDayConvention.UNADJUSTED.value)
        ),
        end_of_month=end_of_month,
        holidays=frozenset(date.fromisoformat(h) for h in holiday_items),
    )

    yield_raw = row.get("yield_rate")
    clean_raw = row.get("clean_price")
    yield_rate = Decimal(str(yield_raw)) if yield_raw not in (None, "") else None
    clean_price = Decimal(str(clean_raw)) if clean_raw not in (None, "") else None

    obs_raw = row.get("elasticity_observations")
    elasticity_raw = row.get("elasticity")
    ref_qty_raw = row.get("reference_quantity")
    ref_px_raw = row.get("reference_price")

    elasticity = Decimal(str(elasticity_raw)) if elasticity_raw not in (None, "") else None
    ref_qty = Decimal(str(ref_qty_raw)) if ref_qty_raw not in (None, "") else None
    ref_px = Decimal(str(ref_px_raw)) if ref_px_raw not in (None, "") else None

    if obs_raw:
        observations: list[tuple[Decimal, Decimal]] = []
        for entry in obs_raw:
            if isinstance(entry, dict):
                observations.append((Decimal(str(entry["price"])), Decimal(str(entry["quantity"]))))
            else:
                observations.append((Decimal(str(entry[0])), Decimal(str(entry[1]))))
        if elasticity is None:
            elasticity = estimate_price_elasticity(observations)
        if ref_px is None:
            ref_px = observations[0][0]
        if ref_qty is None:
            ref_qty = observations[0][1]

    return MarketQuote(
        instrument_id=instrument_id,
        terms=terms,
        settlement_date=date.fromisoformat(str(row["settlement_date"])),
        yield_rate=yield_rate,
        clean_price=clean_price,
        reference_quantity=ref_qty,
        reference_price=ref_px,
        elasticity=elasticity,
    )
