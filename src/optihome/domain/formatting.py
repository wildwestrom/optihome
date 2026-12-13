"""Pure Korean real-estate price formatting helpers."""

from __future__ import annotations

from optihome.domain.models import Deal

_MANWON_PER_EOK: int = 10_000


def format_manwon(amount_manwon: int) -> str:
    """Format an amount in manwon using Korean ``억`` and ``만원`` units.

    Examples: ``120_000`` -> ``"12억"``, ``125_000`` -> ``"12억 5,000만원"``,
    ``1_500`` -> ``"1,500만원"``, ``60`` -> ``"60만원"``.
    """
    if amount_manwon >= _MANWON_PER_EOK:
        eok, rem = divmod(amount_manwon, _MANWON_PER_EOK)
        if rem == 0:
            return f"{eok:,}억"
        return f"{eok:,}억 {rem:,}만원"
    return f"{amount_manwon:,}만원"


def format_deal_price(
    deal: Deal,
    amount_manwon: int,
    monthly_rent_manwon: int = 0,
) -> str:
    """Format a transaction or listing price according to its ``Deal`` type."""
    if deal is Deal.WOLSE:
        return f"{format_manwon(amount_manwon)} / 월 {format_manwon(monthly_rent_manwon)}"
    return format_manwon(amount_manwon)
