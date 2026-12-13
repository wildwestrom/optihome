"""Tests for Korean real-estate price formatting helpers."""

from __future__ import annotations

import pytest

from optihome.domain import Deal, format_deal_price, format_manwon


@pytest.mark.parametrize(
    ("amount_manwon", "expected"),
    [
        (0, "0만원"),
        (60, "60만원"),
        (1_500, "1,500만원"),
        (9_999, "9,999만원"),
        (10_000, "1억"),
        (30_000, "3억"),
        (120_000, "12억"),
        (15_000, "1억 5,000만원"),
        (27_500, "2억 7,500만원"),
        (109_000, "10억 9,000만원"),
        (125_000, "12억 5,000만원"),
    ],
)
def test_format_manwon_uses_eok_and_manwon(amount_manwon: int, expected: str) -> None:
    assert format_manwon(amount_manwon) == expected


def test_format_deal_price_formats_sale_jeonse_and_wolse() -> None:
    assert format_deal_price(Deal.SALE, 125_000) == "12억 5,000만원"
    assert format_deal_price(Deal.JEONSE, 30_000) == "3억"
    assert format_deal_price(Deal.WOLSE, 15_000, 60) == "1억 5,000만원 / 월 60만원"
    assert format_deal_price(Deal.WOLSE, 1_500, 85) == "1,500만원 / 월 85만원"
