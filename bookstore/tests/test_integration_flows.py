"""End-to-end user flows through the HTTP layer (Stripe and e-mail are mocked)."""

import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse

from catalog.models import Book, Order

from .factories import BookFactory, CategoryFactory, OrderFactory, OrderItemFactory, UserFactory

pytestmark = pytest.mark.django_db

PWD = "Tr0ub4dor&3-long"


def register(client, username="reader"):
    return client.post(reverse("accounts:register"), {
        "username": username, "email": f"{username}@example.com", "password1": PWD, "password2": PWD,
    })


def add_to_cart(client, book, quantity=1):
    return client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": quantity})


def signed_webhook(client, payload, secret="whsec_example"):
    body = json.dumps(payload)
    ts = int(time.time())
    digest = hmac.new(secret.encode(), f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()
    return client.post(reverse("catalog:stripe_webhook"), body, content_type="application/json",
                       HTTP_STRIPE_SIGNATURE=f"t={ts},v1={digest}")


def completed_event(session_id, amount, currency="uah", status="paid"):
    return {"object": "event", "type": "checkout.session.completed", "data": {"object": {
        "object": "checkout.session", "id": session_id, "payment_status": status,
        "currency": currency, "amount_total": amount}}}


def test_flow_register_then_login_then_logout(client):
    assert register(client).status_code == 302
    assert "_auth_user_id" not in client.session
    response = client.post(reverse("accounts:login"), {"username": "reader", "password": PWD})
    assert response.url == reverse("catalog:book_list")
    assert "_auth_user_id" in client.session
    client.post(reverse("accounts:logout"))
    assert "_auth_user_id" not in client.session


def test_flow_login_with_wrong_password_fails(client):
    UserFactory(username="reader")
    response = client.post(reverse("accounts:login"), {"username": "reader", "password": "nope"})
    assert response.status_code == 200
    assert response.context["form"].errors


def test_flow_anonymous_checkout_redirects_to_login_and_back(client, book):
    add_to_cart(client, book)
    response = client.post(reverse("catalog:checkout"), {"email": "a@b.com"})
    assert response.url.startswith(reverse("accounts:login"))
    UserFactory(username="reader")
    assert client.post(response.url, {"username": "reader", "password": "S3cure-pass-for-tests"}).status_code == 302


def test_flow_browse_search_open_detail_add_to_cart(client):
    cat = CategoryFactory(slug="prog")
    target = BookFactory(title="Fluent Python", category=cat, stock=3)
    BookFactory(title="Cooking 101")
    listing = client.get(reverse("catalog:book_list"), {"q": "fluent", "category": "prog"})
    assert [b.pk for b in listing.context["books"]] == [target.pk]
    detail = client.get(reverse("catalog:book_detail", args=[target.pk]))
    assert detail.status_code == 200
    add_to_cart(client, target, 2)
    assert client.get(reverse("catalog:cart")).context["items"][0]["quantity"] == 2


def test_flow_cart_accumulates_same_book(client, book):
    add_to_cart(client, book, 1)
    add_to_cart(client, book, 2)
    assert client.get(reverse("catalog:cart")).context["items"][0]["quantity"] == 3


def test_flow_cannot_exceed_stock_across_multiple_adds(client, book):
    add_to_cart(client, book, 4)
    add_to_cart(client, book, 4)
    assert client.get(reverse("catalog:cart")).context["items"][0]["quantity"] == 4


def test_flow_full_purchase_creates_order_and_clears_cart(auth_client, book, mailoutbox,
                                                          django_capture_on_commit_callbacks):
    add_to_cart(auth_client, book, 2)
    with django_capture_on_commit_callbacks(execute=True):
        response = auth_client.post(reverse("catalog:checkout"), {"email": "buyer@example.com"})
    order = Order.objects.get()
    assert response.url == reverse("catalog:order_detail", args=[order.pk])
    assert order.total == book.price * 2
    assert order.items.get().title == book.title
    assert auth_client.get(reverse("catalog:cart")).context["items"] == []
    assert [m.to for m in mailoutbox] == [["buyer@example.com"]]


def test_flow_order_snapshot_keeps_price_after_catalog_change(auth_client, book):
    add_to_cart(auth_client, book, 1)
    auth_client.post(reverse("catalog:checkout"), {"email": "a@b.com"})
    Book.objects.filter(pk=book.pk).update(price="999.00")
    assert Order.objects.get().total == book.price


def test_flow_double_submit_does_not_create_duplicate_order(auth_client, book):
    add_to_cart(auth_client, book)
    auth_client.post(reverse("catalog:checkout"), {"email": "a@b.com"})
    assert Order.objects.count() == 1


def test_flow_checkout_blocked_when_stock_dropped(auth_client, book):
    add_to_cart(auth_client, book, 3)
    Book.objects.filter(pk=book.pk).update(stock=1)
    response = auth_client.post(reverse("catalog:checkout"), {"email": "a@b.com"})
    assert response.status_code == 302
    assert Order.objects.count() == 0


def test_flow_pay_with_stripe_then_webhook_marks_paid(auth_client, book, stripe_settings):
    add_to_cart(auth_client, book, 2)
    auth_client.post(reverse("catalog:checkout"), {"email": "a@b.com"})
    order = Order.objects.get()
    session = SimpleNamespace(id="cs_flow", url="https://checkout.stripe.com/c/cs_flow", status="open")
    with patch("stripe.checkout.Session.create", return_value=session):
        response = auth_client.post(reverse("catalog:order_pay", args=[order.pk]))
    assert response.url == session.url
    webhook = signed_webhook(Client(), completed_event("cs_flow", 8500))
    assert webhook.status_code == 200
    order.refresh_from_db()
    assert order.paid_at is not None
    assert "Оплачено" in auth_client.get(reverse("catalog:order_detail", args=[order.pk])).content.decode()


def test_flow_webhook_rejects_forged_signature(client, stripe_settings):
    OrderFactory(stripe_session_id="cs_forged")
    response = signed_webhook(client, completed_event("cs_forged", 0), secret="wrong")
    assert response.status_code == 400


def test_flow_retry_payment_reuses_existing_stripe_session(auth_client, user, stripe_settings):
    order = OrderFactory(user=user, stripe_session_id="cs_old")
    OrderItemFactory(order=order)
    session = SimpleNamespace(id="cs_old", url="https://checkout.stripe.com/c/cs_old", status="open")
    with patch("stripe.checkout.Session.retrieve", return_value=session) as retrieve, \
            patch("stripe.checkout.Session.create") as create:
        response = auth_client.post(reverse("catalog:order_pay", args=[order.pk]))
    assert response.url == session.url
    retrieve.assert_called_once()
    create.assert_not_called()


def test_flow_expired_stripe_session_shows_message(auth_client, user, stripe_settings):
    order = OrderFactory(user=user, stripe_session_id="cs_exp")
    session = SimpleNamespace(id="cs_exp", url=None, status="expired")
    with patch("stripe.checkout.Session.retrieve", return_value=session):
        response = auth_client.post(reverse("catalog:order_pay", args=[order.pk]), follow=True)
    assert "Термін оплати минув" in response.content.decode()


def test_flow_user_cannot_see_or_pay_another_users_order(auth_client, stripe_settings):
    foreign = OrderFactory()
    assert auth_client.get(reverse("catalog:order_detail", args=[foreign.pk])).status_code == 404
    assert auth_client.post(reverse("catalog:order_pay", args=[foreign.pk])).status_code == 404


def test_flow_catalog_editor_group_manages_books():
    editor = get_user_model().objects.create_user("ed", password=PWD)
    editor.groups.add(Group.objects.get(name="Catalog editors"))
    client = Client()
    client.post(reverse("accounts:login"), {"username": "ed", "password": PWD})
    cat = CategoryFactory()
    client.post(reverse("catalog:book_create"), {
        "title": "Editorial", "new_authors": "Ed", "category": cat.pk, "price": "5.00", "stock": 1})
    book = Book.objects.get(title="Editorial")
    page = client.get(reverse("catalog:book_detail", args=[book.pk])).content.decode()
    assert reverse("catalog:book_update", args=[book.pk]) in page


def test_flow_switch_language_and_continue_shopping(client, book):
    client.post(reverse("set_language"), {"language": "en", "next": "/"})
    add_to_cart(client, book, 1)
    html = client.get(reverse("catalog:cart")).content.decode()
    assert "Your cart is empty." not in html and "Clear cart" in html
    client.post(reverse("set_language"), {"language": "uk", "next": "/"})
    assert "Очистити кошик" in client.get(reverse("catalog:cart")).content.decode()


def test_flow_admin_site_requires_staff_and_lists_models(client, db):
    admin = UserFactory(is_staff=True, is_superuser=True)
    assert client.get("/admin/").status_code == 302
    client.force_login(admin)
    for name in ("book", "category", "order"):
        assert client.get(f"/admin/catalog/{name}/").status_code == 200
    assert client.get("/admin/accounts/user/add/").status_code == 200


def test_flow_admin_changelist_features(client, book):
    admin = UserFactory(is_staff=True, is_superuser=True)
    client.force_login(admin)
    order = OrderFactory()
    OrderItemFactory(order=order)
    assert client.get("/admin/catalog/category/").status_code == 200
    assert client.get("/admin/catalog/book/", {"q": "Python"}).status_code == 200
    assert client.get(f"/admin/catalog/order/{order.pk}/change/").status_code == 200
    assert client.get("/admin/catalog/order/add/").status_code == 403
    assert client.post(f"/admin/catalog/order/{order.pk}/delete/").status_code == 403
