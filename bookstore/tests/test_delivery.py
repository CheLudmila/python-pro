"""Delivery methods, promo codes and the cost of an order."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from catalog.checkout import place_order
from catalog.models import Book, DeliveryMethod, Order, PromoCode
from catalog.orders import cancel_order
from catalog.pricing import CheckoutError, make_quote

from .factories import (
    AddressFactory, BookFactory, DeliveryMethodFactory, PromoCodeFactory, AdminFactory, UserFactory,
)

pytestmark = pytest.mark.django_db
D = Decimal
ORDERS, QUOTE = "/api/v1/orders/", "/api/v1/cart/quote/"


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def api(user):
    return api_for(user)


@pytest.fixture
def cart(api, book):
    """Two copies for 85.00 UAH."""
    api.post("/api/v1/cart/items/", {"book_id": book.pk, "quantity": 2})
    return book


# Calculation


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


# Checkout


def test_order_copies_prices_address_and_discount(api, user, cart):
    method, address, promo = DeliveryMethodFactory(), AddressFactory(user=user), PromoCodeFactory(code="ten")
    choices = {"delivery_method": method.pk, "address": address.pk, "promo_code": " Ten "}
    quote = api.post(QUOTE, choices).data
    assert quote == {
        "goods": "85.00", "discount": "8.50", "promo_code": "TEN", "loyalty_percent": 0, "delivery": "80.00",
        "first_order_discount": "0.00", "bonus_used": "0.00",
        "total": "156.50",
    }
    assert not Order.objects.exists()
    data = api.post(ORDERS, choices).data
    method.price, promo.value, cart.price = D("1"), D("50"), D("1")
    for changed in (method, promo, cart):
        changed.save()
    address.delete()
    data = api.get(f"{ORDERS}{data['id']}/").data
    assert (data["goods_total"], data["discount"], data["delivery_price"], data["total"]) == (
        "85.00", "8.50", "80.00", "156.50")
    assert (data["recipient"], data["phone"]) == ("Леся Українка", "+380441234567")
    assert data["delivery_address"] == "Київ, вул. Саксаганського, 97"
    assert (data["delivery_method"], data["promo_code"]) == (method.name, "TEN")


def test_delivery_choice_is_required_when_the_shop_delivers(api, user, cart):
    courier, pickup = DeliveryMethodFactory(), DeliveryMethodFactory(price=0, needs_address=False)
    disabled = DeliveryMethodFactory(is_active=False)
    foreign = AddressFactory()
    assert "delivery_method" in api.post(ORDERS).data
    assert "delivery_method" in api.post(ORDERS, {"delivery_method": disabled.pk}).data
    assert "address" in api.post(ORDERS, {"delivery_method": courier.pk}).data
    assert "address" in api.post(ORDERS, {"delivery_method": courier.pk, "address": foreign.pk}).data
    own = AddressFactory(user=user)
    response = api.post(ORDERS, {"delivery_method": pickup.pk, "address": own.pk})
    assert response.status_code == 201
    assert response.data["delivery_address"] == ""  # nothing is delivered


def test_site_checkout_previews_then_orders(auth_client, user, cart):
    method, address = DeliveryMethodFactory(), AddressFactory(user=user)
    PromoCodeFactory(code="TEN")
    url = reverse("catalog:checkout")
    form = auth_client.get(reverse("catalog:cart")).context["form"]
    assert form.fields["address"].initial == address
    data = form.initial | {"delivery_method": method.pk, "address": address.pk, "promo_code": "ten"}
    page = auth_client.post(url, data | {"preview": "1"})
    assert page.context["quote"].total == D("156.50") and "156,50" in page.content.decode()
    assert not Order.objects.exists()
    page = auth_client.post(url, data, follow=True).content.decode()
    assert "156,50" in page and "TEN" in page and "Леся Українка" in page
    assert Order.objects.get().total == D("156.50")


def test_site_shows_errors_next_to_the_fields(auth_client, cart):
    method = DeliveryMethodFactory()
    data = {"email": "a@b.com", "delivery_method": method.pk}
    form = auth_client.post(reverse("catalog:checkout"), data).context["form"]
    assert form.errors["address"] == ["Оберіть адресу доставки."]
    DeliveryMethod.objects.all().delete()
    form = auth_client.post(reverse("catalog:checkout"), data | {"promo_code": "NOPE"}).context["form"]
    assert "promo_code" in form.errors
    assert not Order.objects.exists()


@pytest.mark.parametrize("next_url, target", [("/cart/", "/cart/"), ("https://evil.example/", None)])
def test_new_address_returns_to_checkout(auth_client, next_url, target):
    response = auth_client.post(reverse("accounts:address_create"), {
        "recipient": "A", "phone": "+380441234567", "city": "B", "street": "C", "next": next_url,
    })
    assert response.url == (target or reverse("accounts:addresses"))


def test_order_for_nothing_is_paid_at_once(api, cart):
    PromoCodeFactory(code="FREE", value=100)
    data = api.post(ORDERS, {"promo_code": "FREE"}).data
    assert (data["total"], data["status"]) == ("0.00", "paid")
    assert [entry["status"] for entry in data["history"]] == ["new", "paid"]


# Promo code rules


@pytest.mark.parametrize("fields, message", [
    ({"is_active": False}, "немає"),
    ({"starts_at": timedelta(hours=1)}, "немає"),
    ({"ends_at": -timedelta(hours=1)}, "немає"),
    ({"min_total": D("85.01")}, "від 85.01"),
    ({"max_uses": 0}, "вичерпано"),
])
def test_promo_code_refusals(api, cart, fields, message):
    fields = {name: timezone.now() + v if isinstance(v, timedelta) else v for name, v in fields.items()}
    PromoCodeFactory(code="CODE", **fields)
    response = api.post(ORDERS, {"promo_code": "CODE"})
    assert response.status_code == 400
    assert message in response.data["promo_code"][0]
    cart.refresh_from_db()
    assert cart.stock == 5


def test_promo_code_once_per_user_until_cancelled(api, cart):
    PromoCodeFactory(code="ONCE")

    def order():
        api.post("/api/v1/cart/items/", {"book_id": cart.pk})
        return api.post(ORDERS, {"promo_code": "ONCE"})

    first = order()
    assert first.status_code == 201
    assert "вже використали" in order().data["promo_code"][0]
    cancel_order(Order.objects.get(pk=first.data["id"]))
    assert order().status_code == 201


@pytest.mark.parametrize("fields", [
    {"value": D("100.01")}, {"value": 0},
    {"starts_at": timezone.now(), "ends_at": timezone.now() - timedelta(days=1)},
])
def test_wrong_promo_codes_are_rejected_everywhere(fields):
    promo = PromoCode(**{"code": "X", "value": D("5"), **fields})
    with pytest.raises(ValidationError):
        promo.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        promo.save()
    response = api_for(AdminFactory()).post("/api/v1/promo-codes/", {"code": "X", "value": "5", **fields})
    assert response.status_code == 400


# Payment


@pytest.mark.parametrize("promo_code, lines", [("", [(2, 4250), (1, 8000)]), ("TEN", [(1, 15650)])])
def test_stripe_gets_the_final_amount(auth_client, user, cart, stripe_settings, promo_code, lines):
    PromoCodeFactory(code="TEN")
    order = place_order(user, "a@b.com", DeliveryMethodFactory(needs_address=False), promo_code=promo_code)
    session = SimpleNamespace(id="cs_1", url="https://checkout.stripe.com/x", status="open")
    with patch("stripe.checkout.Session.create", return_value=session) as create:
        auth_client.post(reverse("catalog:order_pay", args=[order.pk]))
    sent = [(line["quantity"], line["price_data"]["unit_amount"]) for line in create.call_args.kwargs["line_items"]]
    assert sent == lines
    assert sum(quantity * amount for quantity, amount in sent) == order.total * 100


# Staff


def test_api_management_and_visibility(api, user, cart):
    staff = api_for(AdminFactory())
    created = staff.post("/api/v1/promo-codes/", {"code": " spring ", "value": "5"}).data
    assert created["code"] == "SPRING"
    assert "code" in staff.post("/api/v1/promo-codes/", {"code": "spring", "value": "5"}).data
    assert api.get("/api/v1/promo-codes/").status_code == 403
    method = DeliveryMethodFactory(needs_address=False)
    DeliveryMethodFactory(is_active=False)
    methods = "/api/v1/delivery-methods/"
    assert APIClient().get(methods).data["count"] == 1
    assert staff.get(methods).data["count"] == 2
    assert api.post(methods, {"name": "X", "price": "1"}).status_code == 403
    response = api.post(ORDERS, {"delivery_method": method.pk, "promo_code": "SPRING"})
    assert response.status_code == 201, response.data
    assert staff.delete(f"{methods}{method.pk}/").status_code == 409
    assert staff.delete(f"/api/v1/promo-codes/{created['id']}/").status_code == 409


def test_tracking_number(api, auth_client, user, cart):
    order = place_order(user, "a@b.com", DeliveryMethodFactory(needs_address=False))
    Order.objects.update(status="paid")
    url = f"{ORDERS}{order.pk}/"
    assert api.patch(url, {"tracking_number": "HACK"}).data.get("tracking_number", "") == ""
    data = api_for(AdminFactory()).post(f"{url}ship/", {"tracking_number": "204500"}).data
    assert (data["status"], data["tracking_number"]) == ("shipped", "204500")
    assert "204500" in auth_client.get(reverse("catalog:order_detail", args=[order.pk])).content.decode()


def test_admin_pages_and_demo_data(client):
    call_command("seed_demo")
    call_command("seed_demo")
    assert (DeliveryMethod.objects.count(), PromoCode.objects.count()) == (3, 2)
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    for model in ("deliverymethod", "promocode"):
        assert client.get(f"/admin/catalog/{model}/").status_code == 200
        assert client.get(f"/admin/catalog/{model}/add/").status_code == 200


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
@pytest.mark.django_db(transaction=True)
def test_parallel_orders_do_not_exceed_promo_limit():
    PromoCodeFactory(code="TWO", max_uses=2)
    buyers, barrier = UserFactory.create_batch(5), Barrier(5)
    for buyer in buyers:  # different books: only the promo code is contended
        api_for(buyer).post("/api/v1/cart/items/", {"book_id": BookFactory().pk})

    def order(buyer):
        try:
            barrier.wait(timeout=10)
            place_order(buyer, "a@b.com", promo_code="TWO")
            return True
        except CheckoutError:
            return False
        finally:
            connection.close()

    with ThreadPoolExecutor(5) as pool:
        assert sum(pool.map(order, buyers)) == 2
    assert Order.objects.count() == 2
