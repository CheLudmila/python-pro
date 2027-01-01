"""REST API tests: every request goes through DRF's ``APIClient`` with a real JWT."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle
from rest_framework_simplejwt.tokens import AccessToken

from catalog.models import Book, Cart, CartItem, Category, Order
from config.middleware import show_toolbar

from .factories import (
    AuthorFactory, BookFactory, CategoryFactory, OrderFactory, OrderItemFactory, PaidOrderFactory, AdminFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

BOOKS = "/api/v1/books/"
CATEGORIES = "/api/v1/categories/"
CART = "/api/v1/cart/"
CART_ITEMS = "/api/v1/cart/items/"
ORDERS = "/api/v1/orders/"
TOKEN = "/api/v1/token/"


@pytest.fixture(autouse=True)
def _reset_throttling():
    cache.clear()
    yield
    cache.clear()


def client_for(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")
    return client


@pytest.fixture
def anon():
    return APIClient()


@pytest.fixture
def api(user):
    return client_for(user)


@pytest.fixture
def admin_api(db):
    return client_for(AdminFactory())


@pytest.fixture
def book_data(category):
    return {
        "title": "New", "author_ids": [AuthorFactory().pk], "price": "10.00", "stock": 3, "category_id": category.pk,
    }


# JWT


def test_token_obtain_returns_working_access_token(anon, user, password):
    response = anon.post(TOKEN, {"username": user.username, "password": password})
    assert response.status_code == 200
    anon.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")
    assert anon.get(CART).status_code == 200


def test_token_obtain_rejects_wrong_password(anon, user):
    assert anon.post(TOKEN, {"username": user.username, "password": "wrong"}).status_code == 401


def test_token_refresh_issues_new_access_token(anon, user, password):
    refresh = anon.post(TOKEN, {"username": user.username, "password": password}).data["refresh"]
    response = anon.post(f"{TOKEN}refresh/", {"refresh": refresh})
    assert response.status_code == 200
    assert "access" in response.data


def test_token_verify(anon, user):
    assert anon.post(f"{TOKEN}verify/", {"token": str(AccessToken.for_user(user))}).status_code == 200
    assert anon.post(f"{TOKEN}verify/", {"token": "garbage"}).status_code == 401


def test_expired_token_is_rejected(anon, user):
    token = AccessToken.for_user(user)
    token.set_exp(lifetime=-timedelta(minutes=1))
    anon.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert anon.get(CART).status_code == 401


# Books


def test_books_are_public_with_nested_category(anon, book):
    response = anon.get(BOOKS)
    assert response.status_code == 200
    result = response.data["results"][0]
    assert result["price"] == "42.50"
    assert result["category"] == {"id": book.category.pk, "name": "Programming", "name_en": "", "slug": "programming"}


def test_books_are_paginated_by_20(anon, category):
    BookFactory.create_batch(25, category=category)
    first = anon.get(BOOKS).data
    second = anon.get(BOOKS, {"page": 2}).data
    assert (first["count"], len(first["results"]), len(second["results"])) == (25, 20, 5)
    assert first["next"] and second["next"] is None


@pytest.mark.parametrize("params, expected", [
    ({"category": "python"}, {"Cheap", "Sold out"}),
    ({"author": "guid"}, {"Cheap"}),
    ({"price_min": "50"}, {"Expensive", "Sold out"}),
    ({"price_max": "50"}, {"Cheap", "Sold out"}),
    ({"in_stock": "true"}, {"Cheap", "Expensive"}),
    ({"in_stock": "false"}, {"Sold out"}),
    ({"search": "expens"}, {"Expensive"}),
    ({"category": "python", "in_stock": "true"}, {"Cheap"}),
])
def test_book_filters(anon, params, expected):
    python = CategoryFactory(slug="python")
    BookFactory(title="Cheap", author="Guido", price="10.00", category=python)
    BookFactory(title="Expensive", author="Chef", price="90.00")
    BookFactory(title="Sold out", author="Nobody", price="50.00", stock=0, category=python)
    assert {item["title"] for item in anon.get(BOOKS, params).data["results"]} == expected


def test_invalid_filter_value_is_rejected(anon):
    assert anon.get(BOOKS, {"price_min": "abc"}).status_code == 400


def test_book_ordering(anon):
    for price in ("20.00", "30.00", "10.00"):
        BookFactory(price=price)
    prices = [item["price"] for item in anon.get(BOOKS, {"ordering": "-price"}).data["results"]]
    assert prices == ["30.00", "20.00", "10.00"]


def test_missing_book_returns_404(anon):
    assert anon.get(f"{BOOKS}999/").status_code == 404


def test_admin_creates_updates_and_deletes_book(admin_api, book_data):
    created = admin_api.post(BOOKS, book_data)
    assert created.status_code == 201
    assert created.data["category"]["slug"] == "programming"
    url = f"{BOOKS}{created.data['id']}/"
    assert admin_api.patch(url, {"price": "15.50"}).data["price"] == "15.50"
    assert admin_api.delete(url).status_code == 204
    assert not Book.objects.exists()


@pytest.mark.parametrize("field, value", [("price", "-1"), ("stock", -1), ("title", ""), ("category_id", 999)])
def test_book_validation(admin_api, book_data, field, value):
    response = admin_api.post(BOOKS, book_data | {field: value})
    assert response.status_code == 400
    assert field in response.data


def test_only_admin_can_write_books(anon, api, book, book_data):
    assert anon.post(BOOKS, book_data).status_code == 401
    assert api.post(BOOKS, book_data).status_code == 403
    assert api.patch(f"{BOOKS}{book.pk}/", {"price": "1"}).status_code == 403
    assert api.delete(f"{BOOKS}{book.pk}/").status_code == 403
    book.refresh_from_db()
    assert book.price == Decimal("42.50")


# Categories


def test_categories_are_public_with_book_count(anon, category):
    BookFactory.create_batch(2, category=category)
    response = anon.get(CATEGORIES)
    assert response.status_code == 200
    assert response.data["results"][0]["book_count"] == 2


def test_admin_creates_category(admin_api):
    response = admin_api.post(CATEGORIES, {"name": "Poetry", "slug": "poetry"})
    assert response.status_code == 201
    assert response.data["book_count"] == 0


def test_category_slug_must_be_unique(admin_api, category):
    assert admin_api.post(CATEGORIES, {"name": "Copy", "slug": category.slug}).status_code == 400


def test_user_cannot_create_category(api):
    assert api.post(CATEGORIES, {"name": "Poetry", "slug": "poetry"}).status_code == 403


def test_category_with_books_cannot_be_deleted(admin_api, book):
    assert admin_api.delete(f"{CATEGORIES}{book.category.pk}/").status_code == 409
    empty = CategoryFactory()
    assert admin_api.delete(f"{CATEGORIES}{empty.pk}/").status_code == 204
    assert list(Category.objects.all()) == [book.category]


# Cart


def test_cart_and_orders_require_authentication(anon):
    for url in (CART, CART_ITEMS, ORDERS):
        assert anon.get(url).status_code == 401


def test_new_cart_is_empty(api):
    assert api.get(CART).data == {"items": [], "total": "0.00"}


def test_added_book_is_nested_in_cart(api, book):
    assert api.post(CART_ITEMS, {"book_id": book.pk, "quantity": 2}).status_code == 201
    data = api.get(CART).data
    assert data["total"] == "85.00"
    assert data["items"][0]["book"]["title"] == "Python 101"


def test_adding_same_book_again_increases_quantity(api, book):
    api.post(CART_ITEMS, {"book_id": book.pk, "quantity": 2})
    assert api.post(CART_ITEMS, {"book_id": book.pk}).data["quantity"] == 3
    assert CartItem.objects.count() == 1


def test_cart_quantity_is_limited_by_stock(api, book):
    assert api.post(CART_ITEMS, {"book_id": book.pk, "quantity": 0}).status_code == 400
    item = api.post(CART_ITEMS, {"book_id": book.pk, "quantity": 4}).data
    assert api.post(CART_ITEMS, {"book_id": book.pk, "quantity": 2}).status_code == 400
    url = f"{CART_ITEMS}{item['id']}/"
    assert api.patch(url, {"quantity": 6}).status_code == 400
    assert api.patch(url, {"quantity": 5}).data["quantity"] == 5


def test_remove_item_and_clear_cart(api, book):
    item = api.post(CART_ITEMS, {"book_id": book.pk}).data
    api.post(CART_ITEMS, {"book_id": BookFactory().pk})
    assert api.delete(f"{CART_ITEMS}{item['id']}/").status_code == 204
    assert CartItem.objects.count() == 1
    assert api.delete(f"{CART}clear/").status_code == 204
    assert CartItem.objects.count() == 0


def test_foreign_cart_items_are_hidden(api, book):
    other = CartItem.objects.create(cart=Cart.objects.create(user=UserFactory()), book=book, quantity=1)
    url = f"{CART_ITEMS}{other.pk}/"
    assert api.get(url).status_code == 404
    assert api.patch(url, {"quantity": 2}).status_code == 404
    assert api.delete(url).status_code == 404
    assert api.delete(f"{CART}clear/").status_code == 204
    assert CartItem.objects.filter(pk=other.pk).exists()


# Orders


def test_order_is_created_from_cart(api, user, book, mailoutbox, django_capture_on_commit_callbacks):
    api.post(CART_ITEMS, {"book_id": book.pk, "quantity": 2})
    with django_capture_on_commit_callbacks(execute=True):
        response = api.post(ORDERS)
    assert response.status_code == 201
    assert response.data["email"] == user.email
    assert response.data["total"] == "85.00"
    assert response.data["items"][0]["title"] == "Python 101"
    assert api.get(CART).data["items"] == []
    assert [mail.to for mail in mailoutbox] == [[user.email]]


def test_order_keeps_price_after_catalog_change(api, book):
    api.post(CART_ITEMS, {"book_id": book.pk})
    order = api.post(ORDERS, {"email": "other@example.com"}).data
    Book.objects.update(price="999.00")
    data = api.get(f"{ORDERS}{order['id']}/").data
    assert (data["email"], data["total"]) == ("other@example.com", "42.50")


def test_order_needs_available_books(api, book):
    assert api.post(ORDERS).status_code == 400
    api.post(CART_ITEMS, {"book_id": book.pk, "quantity": 2})
    Book.objects.update(stock=1)
    assert api.post(ORDERS).status_code == 400
    assert not Order.objects.exists()
    assert CartItem.objects.count() == 1


def test_order_needs_email(book):
    api = client_for(UserFactory(email=""))
    api.post(CART_ITEMS, {"book_id": book.pk})
    response = api.post(ORDERS)
    assert response.status_code == 400
    assert "email" in response.data


def test_client_cannot_set_protected_order_fields(api, user):
    order = OrderFactory(user=user)
    response = api.patch(f"{ORDERS}{order.pk}/", {"email": "new@example.com", "paid_at": "2026-01-01T00:00Z"})
    assert response.status_code == 200
    order.refresh_from_db()
    assert (order.email, order.paid_at) == ("new@example.com", None)


def test_user_sees_only_own_orders(api, user):
    own, foreign = OrderFactory(user=user), OrderFactory()
    assert [item["id"] for item in api.get(ORDERS).data["results"]] == [str(own.pk)]
    assert api.get(f"{ORDERS}{foreign.pk}/").status_code == 404
    assert api.delete(f"{ORDERS}{foreign.pk}/").status_code == 404


def test_admin_reads_but_does_not_change_foreign_orders(admin_api):
    order = OrderFactory()
    url = f"{ORDERS}{order.pk}/"
    assert admin_api.get(url).data["user"] == order.user.username
    assert admin_api.patch(url, {"email": "x@example.com"}).status_code == 403
    assert admin_api.delete(url).status_code == 403


def test_order_filters(api, user):
    paid, unpaid = PaidOrderFactory(user=user), OrderFactory(user=user)
    OrderItemFactory(order=paid)
    today = timezone.localdate()

    def ids(**params):
        return {item["id"] for item in api.get(ORDERS, params).data["results"]}

    assert ids(paid="true") == {str(paid.pk)}
    assert ids(paid="false") == {str(unpaid.pk)}
    assert ids(created_after=today, created_before=today) == {str(paid.pk), str(unpaid.pk)}
    assert ids(created_after=today + timedelta(days=1)) == set()


def test_order_can_be_deleted_only_before_payment_starts(api, user):
    paid = PaidOrderFactory(user=user)
    started = OrderFactory(user=user, stripe_session_id="cs_test_1")
    fresh = OrderFactory(user=user)
    assert api.patch(f"{ORDERS}{paid.pk}/", {"email": "x@example.com"}).status_code == 409
    assert api.delete(f"{ORDERS}{paid.pk}/").status_code == 409
    assert api.delete(f"{ORDERS}{started.pk}/").status_code == 409
    assert api.delete(f"{ORDERS}{fresh.pk}/").status_code == 204
    assert set(Order.objects.all()) == {paid, started}


# Throttling, CORS, documentation


@pytest.mark.parametrize("scope", ["anon", "user"])
def test_requests_are_throttled(monkeypatch, anon, api, scope):
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, scope, "2/minute")
    client = anon if scope == "anon" else api
    assert [client.get(BOOKS).status_code for _ in range(3)] == [200, 200, 429]


def test_login_attempts_are_throttled(monkeypatch, anon):
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, "login", "2/minute")
    data = {"username": "nobody", "password": "wrong"}
    assert [anon.post(TOKEN, data).status_code for _ in range(3)] == [401, 401, 429]


def test_cors_allows_only_configured_origins(anon, settings):
    settings.CORS_ALLOWED_ORIGINS = ["https://shop.example.com"]
    header = "Access-Control-Allow-Origin"
    assert anon.get(BOOKS, HTTP_ORIGIN="https://shop.example.com")[header] == "https://shop.example.com"
    assert header not in anon.get(BOOKS, HTTP_ORIGIN="https://evil.example.com")
    assert header not in anon.get("/", HTTP_ORIGIN="https://shop.example.com")


def test_docs_and_schema_are_public(anon):
    assert reverse("api:docs") == "/api/docs/"
    assert anon.get("/api/docs/").status_code == 200
    schema = anon.get("/api/schema/", {"format": "json"}).json()
    assert {BOOKS, CATEGORIES, CART, CART_ITEMS, ORDERS, TOKEN} <= set(schema["paths"])
    tags = {tag for path in schema["paths"].values() for operation in path.values() for tag in operation["tags"]}
    assert tags == {
        "addresses", "auctions", "authors", "bonuses",
        "books", "categories", "publishers", "cart", "delivery-methods", "loyalty", "news",
        "offers", "orders", "profile", "promo-codes", "promotions", "refunds", "reports", "returns", "reviews",
        "stock-alerts", "token", "wishlist",
    }


def test_debug_toolbar_is_hidden_on_api_pages(rf, settings):
    settings.DEBUG = True
    settings.INTERNAL_IPS = ["127.0.0.1"]
    assert show_toolbar(rf.get("/"))
    assert not show_toolbar(rf.get("/api/docs/"))
