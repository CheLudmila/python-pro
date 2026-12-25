import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from catalog.models import Order

from .factories import BookFactory, OrderFactory, OrderItemFactory, StaffFactory

CARD = {"card_number": "4242 4242 4242 4242", "expiry": "12/40", "cvc": "123"}
pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def demo_payment(settings):
    settings.DEMO_PAYMENT, settings.STRIPE_SECRET_KEY, settings.STRIPE_WEBHOOK_SECRET = True, "", ""


@pytest.fixture
def order(user):
    order = OrderFactory(user=user)
    OrderItemFactory(order=order)
    return order


@pytest.fixture
def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def page(order):
    return reverse("catalog:demo_payment", args=[order.pk])


def api_page(order):
    return f"/api/v1/orders/{order.pk}/demo-payment/"


def test_order_is_paid_once_from_the_site(auth_client, order):
    response = auth_client.post(reverse("catalog:order_pay", args=[order.pk]), follow=True)
    assert response.redirect_chain[-1][0] == page(order) and "4242 4242 4242 4242" in response.content.decode()
    for _click in range(2):
        html = auth_client.post(page(order), CARD, follow=True).content.decode()
        assert "Оплачено" in html
    order.refresh_from_db()
    assert order.status == Order.Status.PAID and order.paid_at
    assert [entry.note for entry in order.history.filter(status="paid")] == ["Demo payment"]


@pytest.mark.parametrize("fields, message", [
    ({"card_number": "4000 0000 0000 0002"}, "Банк відхилив картку"),
    ({"card_number": "4000-0000-0000-9995"}, "недостатньо коштів"),
    ({"card_number": "4111111111111111"}, "лише тестові картки"),
    ({"expiry": "13/40"}, "у форматі ММ/РР"),
    ({"expiry": "11/26"}, "Термін дії картки минув"),
    ({"cvc": "12"}, "Введіть 3 цифри CVC"),
])
def test_refused_card_leaves_the_order_unpaid(auth_client, order, monkeypatch, fields, message):
    from datetime import date

    monkeypatch.setattr("catalog.demo_payment.timezone.localdate", lambda: date(2026, 12, 31))
    assert message in auth_client.post(page(order), CARD | fields).content.decode()
    order.refresh_from_db()
    assert order.status == Order.Status.NEW
    # The last valid month is still accepted, so the buyer can try again.
    auth_client.post(page(order), CARD | {"expiry": "12/26"})
    order.refresh_from_db()
    assert order.status == Order.Status.PAID


@pytest.mark.parametrize("name, value", [
    ("DEMO_PAYMENT", False), ("STRIPE_SECRET_KEY", "sk_test_x"), ("STRIPE_WEBHOOK_SECRET", "whsec_example"),
])
def test_unavailable_in_a_real_shop(auth_client, api, order, settings, name, value):
    setattr(settings, name, value)
    auth_client.post(page(order), CARD)
    assert api.post(api_page(order), CARD).status_code == 409
    order.refresh_from_db()
    assert order.status == Order.Status.NEW


def test_order_with_a_stripe_session_is_not_paid_by_a_demo_card(auth_client, user):
    order = OrderFactory(user=user, stripe_session_id="cs_1")
    auth_client.post(page(order), CARD)
    order.refresh_from_db()
    assert order.status == Order.Status.NEW


def test_only_the_buyer_pays(auth_client, client, api):
    foreign = OrderFactory()
    assert auth_client.post(page(foreign), CARD).status_code == 404
    assert client.get(page(foreign)).status_code == 302
    assert api.post(api_page(foreign), CARD).status_code == 404
    from django.contrib.auth.models import Permission
    staff = StaffFactory()
    staff.user_permissions.add(Permission.objects.get(codename="view_order"))
    api.force_authenticate(staff)
    assert api.post(api_page(foreign), CARD).status_code == 403


def test_api_payment(api, order):
    assert api.post(api_page(order), {}).status_code == 400
    assert "expiry" in api.post(api_page(order), CARD | {"expiry": "01/20"}).data
    declined = api.post(api_page(order), CARD | {"card_number": "4000000000000002"})
    assert declined.status_code == 402
    paid = api.post(api_page(order), CARD)
    assert paid.status_code == 200 and paid.data["status"] == "paid"
    assert api.post(api_page(order), CARD).status_code == 409


def test_cancelled_order_cannot_be_paid(auth_client, api, order):
    auth_client.post(reverse("catalog:order_cancel", args=[order.pk]))
    auth_client.post(page(order), CARD)
    assert api.post(api_page(order), CARD).status_code == 409
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED


@pytest.mark.parametrize("logged_in", [False, True])
def test_quantity_is_changed_in_the_cart(client, user, book, logged_in):
    if logged_in:
        client.force_login(user)
    url = reverse("catalog:cart_update", args=[book.pk])

    def quantity():
        return [item["quantity"] for item in client.get(reverse("catalog:cart")).context["items"]]

    assert "вже немає у вашому кошику" in client.post(url, {"quantity": 1}, follow=True).content.decode()
    client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 2})
    for sent, expected in [(5, 5), (1, 1), (6, 1), (0, 1), (-1, 1), ("x", 1), ("", 1)]:
        client.post(url, {"quantity": sent})
        assert quantity() == [expected], sent
    assert client.get(url).status_code == 405


def test_changed_quantity_changes_the_total_and_the_future_order(auth_client, user, book):
    auth_client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 1})
    before = user.cart.order_id or auth_client.get(reverse("catalog:cart")).context["form"].initial["order_id"]
    update = reverse("catalog:cart_update", args=[book.pk])
    same = auth_client.post(update, {"quantity": 1}, follow=True)
    assert same.context["form"].initial["order_id"] == before
    changed = auth_client.post(update, {"quantity": 3}, follow=True)
    assert "127,50" in changed.content.decode()
    assert changed.context["form"].initial["order_id"] != before


def test_sold_out_book_can_only_be_removed(auth_client, book):
    other = BookFactory(stock=3)
    for item in (book, other):
        auth_client.post(reverse("catalog:cart_add", args=[item.pk]), {"quantity": 1})
    type(book).objects.filter(pk=book.pk).update(stock=0)
    html = auth_client.get(reverse("catalog:cart")).content.decode()
    assert reverse("catalog:cart_update", args=[book.pk]) not in html
    assert reverse("catalog:cart_update", args=[other.pk]) in html
