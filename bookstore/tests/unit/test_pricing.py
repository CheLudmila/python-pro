"""Discounts, delivery and kopiykas are counted right; nothing is saved."""

from decimal import Decimal

import pytest

from catalog.checkout import _to_minor_units
from catalog.models import Book, DeliveryMethod, PromoCode
from catalog.pricing import make_quote

D = Decimal


@pytest.mark.parametrize("kind, value, goods, discount", [
    ("percent", "10", "100.00", "10.00"),
    ("percent", "100", "99.99", "99.99"),
    ("percent", "15", "0.10", "0.02"),  # 0.015 is rounded half up
    ("percent", "33.33", "42.50", "14.17"),
    ("fixed", "50", "100.00", "50.00"),
    ("fixed", "50", "49.99", "49.99"),
])
def test_discount_amount(kind, value, goods, discount):
    promo = PromoCode(kind=kind, value=D(value))
    assert make_quote([(Book(price=D(goods)), 1)], promo=promo).discount == D(discount)


@pytest.mark.parametrize("goods, promo_value, delivery", [
    ("999.99", None, "80"), ("1000.00", None, "0"), ("1000.00", "1", "80"), ("1010.11", "1", "0"),
])
def test_free_delivery_threshold_is_compared_after_discount(goods, promo_value, delivery):
    method = DeliveryMethod(price=D("80"), free_from=D("1000"))
    promo = PromoCode(kind="percent", value=D(promo_value)) if promo_value else None
    quote = make_quote([(Book(price=D(goods)), 1)], method, promo)
    assert quote.delivery == D(delivery)
    assert quote.total == quote.goods - quote.discount + quote.delivery


@pytest.mark.parametrize("amount, expected", [
    (Decimal("0.00"), 0), (Decimal("12.34"), 1234), (Decimal("0.29"), 29), (Decimal("1000.00"), 100000),
])
def test_to_minor_units_is_exact(amount, expected):
    # Generated with AI, reviewed and modified
    assert _to_minor_units(amount) == expected
