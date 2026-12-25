"""The same permissions on the website and in the API, staff groups, manual stock changes, sales report."""

import csv
import os
import subprocess
import sys
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from catalog.models import Book, Order, StockMovement

from .factories import (
    BookFactory, DeliveryMethodFactory, OrderFactory, OrderItemFactory, PaidOrderFactory, StaffFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db
D = Decimal
BOOKS, ORDERS, REPORT = "/api/v1/books/", "/api/v1/orders/", "/api/v1/reports/sales/"


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def member(group, **fields):
    user = StaffFactory(**fields)
    user.groups.add(Group.objects.get(name=group))
    return user


@pytest.fixture
def manager():
    return member("Order managers")


# Permissions


@pytest.mark.parametrize("group, allowed", [(None, False), ("Warehouse", False), ("Catalog editors", True)])
def test_book_rights_are_equal_on_site_and_api(client, book, group, allowed):
    user = member(group) if group else StaffFactory()
    client.force_login(user)
    site = client.get(reverse("catalog:book_update", args=[book.pk])).status_code
    api = api_for(user).patch(f"{BOOKS}{book.pk}/", {"price": "10"}).status_code
    assert (site, api) == ((200, 200) if allowed else (403, 403))


def test_editor_without_staff_flag_works_in_api_too(book):
    user = member("Catalog editors", is_staff=False)
    assert api_for(user).patch(f"{BOOKS}{book.pk}/", {"title": "New"}).status_code == 200


@pytest.mark.parametrize("group, sees, ships, cancels, promo, report", [
    ("Order managers", True, True, True, True, True),
    ("Warehouse", True, True, False, False, False),
    ("Catalog editors", False, False, False, False, False),
])
def test_group_rights_in_api(group, sees, ships, cancels, promo, report):
    api = api_for(member(group))
    paid, other = PaidOrderFactory(), PaidOrderFactory()
    refused = 403 if sees else 404
    assert api.get(ORDERS).data["count"] == (2 if sees else 0)
    assert api.post(f"{ORDERS}{other.pk}/cancel/").status_code == (200 if cancels else refused)
    assert api.post(f"{ORDERS}{paid.pk}/ship/").status_code == (200 if ships else 403)
    assert api.get("/api/v1/promo-codes/").status_code == (200 if promo else 403)
    assert api.get(REPORT).status_code == (200 if report else 403)


def test_groups_in_admin(client, manager):
    order = PaidOrderFactory()
    OrderItemFactory(order=order, title="Кобзар")
    url = reverse("admin:catalog_order_changelist")

    def run(user, action):
        client.force_login(user)
        client.post(url, {"action": action, "_selected_action": [str(order.pk)]})
        order.refresh_from_db()
        return order.status

    warehouse = member("Warehouse")
    assert run(warehouse, "cancel_orders") == "paid"
    assert run(member("Catalog editors"), "mark_shipped") == "paid"
    assert run(warehouse, "mark_shipped") == "shipped"
    change = reverse("admin:catalog_order_change", args=[order.pk])
    client.force_login(warehouse)
    assert "Кобзар" in client.get(change).content.decode()
    client.post(change, {
        "tracking_number": "2045", "status": "new", "email": "x@x.com",
        **{f"{name}-{part}_FORMS": 0 for name in ("items", "history") for part in ("TOTAL", "INITIAL")},
    })
    order.refresh_from_db()
    assert (order.tracking_number, order.status) == ("2045", "shipped")


def test_customer_with_no_rights(user, client):
    client.force_login(user)
    assert client.get(reverse("catalog:sales_report")).status_code == 403
    assert "/reports/sales/" not in client.get("/").content.decode()
    assert api_for(user).get(REPORT).status_code == 403
    assert APIClient().get(REPORT).status_code == 401


# Manual stock changes


def movements(book):
    return list(StockMovement.objects.filter(book=book).order_by("pk").values_list("change", "reason"))


def test_manual_stock_change_is_logged(client, book):
    api = api_for(member("Catalog editors"))
    api.patch(f"{BOOKS}{book.pk}/", {"stock": 8})
    api.patch(f"{BOOKS}{book.pk}/", {"title": "Same stock"})
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    client.post("/admin/catalog/book/", {
        "form-TOTAL_FORMS": 1, "form-INITIAL_FORMS": 1, "form-0-id": book.pk, "form-0-price": "42.50",
        "form-0-stock": 6, "initial-form-0-stock": 8, "_save": "1",
    })
    assert movements(book) == [(3, "manual"), (-2, "manual")]


def test_untouched_stock_survives_a_stale_save(book):
    stale = Book.objects.get(pk=book.pk)
    Book.objects.filter(pk=book.pk).update(stock=1)
    stale.title, stale.keep_stock = "Renamed", True
    stale.save()
    book.refresh_from_db()
    assert (book.title, book.stock, movements(book)) == ("Renamed", 1, [])


# Sales report


def paid(day, *lines, **fields):
    order = PaidOrderFactory(paid_at=timezone.make_aware(datetime.fromisoformat(day)), **fields)
    for title, quantity, price in lines:
        OrderItemFactory(order=order, title=title, quantity=quantity, unit_price=D(price))
    return order


@pytest.fixture
def sales():
    paid("2026-03-01 00:00", ("A", 2, "100"), ("B", 1, "50"), discount=D("25"), delivery_price=D("80"))
    paid("2026-03-02 23:59", ("A", 1, "100"), status="delivered")
    paid("2026-03-03 00:00", ("C", 9, "10"))
    paid("2026-02-28 23:59", ("C", 9, "10"))
    paid("2026-03-01 12:00", ("B", 50, "50"), status="cancelled")
    OrderItemFactory(order=OrderFactory(), title="unpaid")


def test_report_numbers(sales, manager):
    data = api_for(manager).get(REPORT, {"date_from": "2026-03-01", "date_to": "2026-03-02"}).data
    assert {name: data[name] for name in ("orders", "goods", "discount", "delivery", "revenue", "average_order")} == {
        "orders": 2, "goods": "350.00", "discount": "25.00", "delivery": "80.00", "revenue": "405.00",
        "average_order": "202.50",
    }
    assert [tuple(row.values()) for row in data["days"]] == [("2026-03-01", 1, "305.00"), ("2026-03-02", 1, "100.00")]
    assert [tuple(row.values()) for row in data["top_books"]] == [("A", 3, "300.00"), ("B", 1, "50.00")]


def test_report_is_the_same_on_the_site_and_in_csv(client, sales, manager):
    client.force_login(manager)
    url, period = reverse("catalog:sales_report"), {"date_from": "2026-03-01", "date_to": "2026-03-02"}
    assert client.get(url, period).context["report"]["revenue"] == D("405.00")
    response = client.get(url, period | {"format": "csv"})
    assert "sales_2026-03-01_2026-03-02.csv" in response["Content-Disposition"]
    rows = list(csv.reader(response.content.decode("utf-8-sig").splitlines(), delimiter=";"))
    assert rows[1] == ["2026-03-01", "1", "305.00"]
    assert rows[3] == ["Разом", "2", "405.00"]


def test_csv_does_not_contain_formulas(client, manager):
    paid(timezone.localtime().strftime("%Y-%m-%d %H:%M"), ("=HYPERLINK(1)", 1, "10"))
    client.force_login(manager)
    assert "'=HYPERLINK(1)" in client.get(reverse("catalog:sales_report"), {"format": "csv"}).content.decode()


def test_empty_report_and_default_period(client, manager):
    client.force_login(manager)
    page = client.get(reverse("catalog:sales_report"))
    report, today = page.context["report"], timezone.localdate()
    assert (report["date_from"], report["date_to"]) == (today - timedelta(days=29), today)
    assert (report["orders"], report["average_order"]) == (0, D("0"))
    assert "продажів не було" in page.content.decode()


@pytest.mark.parametrize("period", [
    {"date_from": "2026-03-02", "date_to": "2026-03-01"}, {"date_from": "yesterday"},
])
def test_wrong_period(client, manager, period):
    client.force_login(manager)
    assert client.get(reverse("catalog:sales_report"), period).status_code == 400
    assert api_for(manager).get(REPORT, period).status_code == 400


def test_api_flags_sent_as_form_data_keep_defaults(manager):
    api = api_for(manager)
    data = api.post("/api/v1/delivery-methods/", {"name": "Courier", "price": "10"}).data
    assert (data["is_active"], data["needs_address"]) == (True, True)
    assert not BookFactory().stock_movements.exists()
    assert DeliveryMethodFactory().is_active
    assert Order.objects.count() == 0
    assert Permission.objects.filter(codename="ship_order").count() == 1


# Demo users and settings


def test_demo_users_can_log_in_with_their_rights(client):
    call_command("seed_demo", verbosity=0)
    assert not User.objects.exists()
    for _run in range(2):
        call_command("seed_demo", users_password="Demo-pass-1", verbosity=0)
    assert User.objects.count() == 4
    assert client.login(username="demo_manager", password="Demo-pass-1")
    assert client.get(reverse("catalog:sales_report")).status_code == 200
    assert client.login(username="demo_customer", password="Demo-pass-1")
    assert client.get(reverse("catalog:sales_report")).status_code == 403
    assert client.get(reverse("accounts:addresses")).context["addresses"].count() == 1


@pytest.mark.parametrize("env, ok", [
    ({"DJANGO_DEBUG": "0", "DJANGO_SECRET_KEY": ""}, False),
    ({"DJANGO_DEBUG": "0", "DJANGO_SECRET_KEY": "k" * 60, "DJANGO_HTTPS": "1"}, True),
])
def test_production_settings(env, ok):
    code = (
        "import os; os.environ.get('DJANGO_SECRET_KEY') or os.environ.pop('DJANGO_SECRET_KEY', None);"
        "from config import settings as s;"
        "assert s.SECURE_SSL_REDIRECT and s.SESSION_COOKIE_SECURE and s.CSRF_COOKIE_SECURE"
    )
    result = subprocess.run([sys.executable, "-c", code], env=os.environ | env, capture_output=True, text=True)
    assert (result.returncode == 0) is ok, result.stderr
    assert ok or "ImproperlyConfigured" in result.stderr
