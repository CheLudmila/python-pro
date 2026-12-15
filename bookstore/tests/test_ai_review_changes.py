"""Tests for the changes made after the AI code review (see AI_REVIEW.md)."""

import logging
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.urls import reverse

from catalog.checkout import _to_minor_units

from .factories import OrderFactory, OrderItemFactory

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("amount, expected", [
    (Decimal("0.00"), 0), (Decimal("12.34"), 1234), (Decimal("0.29"), 29), (Decimal("1000.00"), 100000),
])
def test_to_minor_units_is_exact(amount, expected):
    # Generated with AI, reviewed and modified
    assert _to_minor_units(amount) == expected


def _post_event(client, session):
    event = SimpleNamespace(type="checkout.session.completed", data=SimpleNamespace(object=session))
    with patch("stripe.Webhook.construct_event", return_value=event):
        return client.post(reverse("catalog:stripe_webhook"), "{}", content_type="application/json")


def test_webhook_logs_amount_mismatch(client, stripe_settings, caplog):
    # Generated with AI, reviewed and modified
    order = OrderFactory(stripe_session_id="cs_m")
    OrderItemFactory(order=order, quantity=1, unit_price="10.00")
    with caplog.at_level(logging.WARNING, logger="catalog.checkout"):
        response = _post_event(client, SimpleNamespace(
            id="cs_m", payment_status="paid", currency="uah", amount_total=999))
    assert response.status_code == 200
    assert "amount mismatch" in caplog.text
    order.refresh_from_db()
    assert order.paid_at is None


def test_webhook_logs_unknown_session(client, stripe_settings, caplog):
    # Generated with AI, reviewed and modified
    with caplog.at_level(logging.WARNING, logger="catalog.checkout"):
        _post_event(client, SimpleNamespace(id="cs_none", payment_status="paid", currency="uah", amount_total=1))
    assert "unknown session cs_none" in caplog.text


def test_webhook_rejects_wrong_currency(client, stripe_settings):
    # Generated with AI, reviewed and modified
    order = OrderFactory(stripe_session_id="cs_c")
    OrderItemFactory(order=order, quantity=1, unit_price="10.00")
    _post_event(client, SimpleNamespace(id="cs_c", payment_status="paid", currency="usd", amount_total=1000))
    order.refresh_from_db()
    assert order.paid_at is None


def test_webhook_ignores_unpaid_session(client, stripe_settings):
    # Generated with AI, reviewed and modified
    order = OrderFactory(stripe_session_id="cs_u")
    OrderItemFactory(order=order, quantity=1, unit_price="10.00")
    _post_event(client, SimpleNamespace(id="cs_u", payment_status="unpaid", currency="uah", amount_total=1000))
    order.refresh_from_db()
    assert order.paid_at is None


def test_cart_items_lock_flag_returns_same_rows(client, book):
    # Generated with AI, reviewed and modified
    from catalog.cart import Cart

    client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 2})
    request = SimpleNamespace(session=client.session)
    cart = Cart(request)
    assert [i["quantity"] for i in cart.items(lock=True)] == [i["quantity"] for i in cart] == [2]
