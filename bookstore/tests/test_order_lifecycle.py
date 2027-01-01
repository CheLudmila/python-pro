"""Order statuses, stock write-off and return, cancellation, Stripe expiry and the data migration."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import stripe
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from catalog.models import Book, Order, StockMovement
from catalog.orders import TRANSITIONS, OrderError, cancel_order, change_status

from .factories import (
    AdminFactory, BookFactory, OrderFactory, OrderItemFactory, PaidOrderFactory, StaffFactory, UserFactory,
)

pytestmark = pytest.mark.django_db
Status = Order.Status
ORDERS = "/api/v1/orders/"


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def buy(user, book, quantity=1):
    """Create an order the way a customer does, through the website."""
    client = Client()
    client.force_login(user)
    client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": quantity})
    client.post(reverse("catalog:checkout"), {"email": "a@b.com"})
    return Order.objects.filter(user=user).first()


def stock(book):
    return Book.objects.get(pk=book.pk).stock


def statuses(order):
    return [entry.status for entry in order.history.all()]


def stripe_session(status):
    return patch("stripe.checkout.Session.retrieve", return_value=SimpleNamespace(id="cs_1", url=None, status=status))


def send_event(event_type, **session):
    event = SimpleNamespace(type=event_type, data=SimpleNamespace(object=SimpleNamespace(**session)))
    with patch("stripe.Webhook.construct_event", return_value=event):
        return Client().post(reverse("catalog:stripe_webhook"), "{}", content_type="application/json")


# Stock


def test_last_copy_is_sold_once_on_site_and_api():
    book = BookFactory(stock=1)
    first = buy(UserFactory(), book)
    assert (stock(book), statuses(first)) == (0, ["new"])
    second = UserFactory()
    assert buy(second, book) is None
    api = api_for(second)
    assert api.post("/api/v1/cart/items/", {"book_id": book.pk}).status_code == 400
    cancel_order(first)
    assert api.post("/api/v1/cart/items/", {"book_id": book.pk}).status_code == 201
    assert api.post(ORDERS).status_code == 201
    assert stock(book) == 0


def test_repeated_submit_of_the_last_copies_returns_the_same_order(auth_client, book):
    auth_client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": book.stock})
    form = auth_client.get(reverse("catalog:cart")).context["form"].initial
    first = auth_client.post(reverse("catalog:checkout"), form)
    again = auth_client.post(reverse("catalog:checkout"), form)
    assert again.url == first.url
    assert (Order.objects.count(), stock(book)) == (1, 0)


def test_cancellation_returns_stock_once(user, book):
    order = buy(user, book, 3)
    assert stock(book) == 2
    cancel_order(order, user)
    assert (order.status, stock(book), statuses(order)) == (Status.CANCELLED, 5, ["new", "cancelled"])
    with pytest.raises(OrderError):
        cancel_order(order, user)
    assert stock(book) == 5
    assert sorted(StockMovement.objects.values_list("change", flat=True)) == [-3, 3]


def test_order_from_before_stock_tracking_returns_nothing(book):
    order = OrderFactory()
    OrderItemFactory(order=order, book=book, quantity=2)
    cancel_order(order)
    assert stock(book) == 5


def test_cancellation_survives_deleted_book(user, book):
    order = buy(user, book)
    book.delete()
    cancel_order(order)
    assert order.status == Status.CANCELLED


def test_editing_a_book_keeps_copies_sold_meanwhile(client, editor, book, user):
    client.force_login(editor)
    url = reverse("catalog:book_update", args=[book.pk])
    assert 'name="initial-stock" value="5"' in client.get(url).content.decode()
    form = {"title": "Renamed", "authors": [book.authors.get().pk], "category": book.category_id,
            "price": "42.50", "stock": 5, "initial-stock": 5}
    buy(user, book, 2)
    assert client.post(url, form).status_code == 302
    book.refresh_from_db()
    assert (book.title, book.stock) == ("Renamed", 3)
    client.post(url, form | {"stock": 9})
    assert stock(book) == 9


# Transitions


@pytest.mark.parametrize("current", Status.values)
@pytest.mark.parametrize("new", Status.values)
def test_every_transition(current, new):
    order = OrderFactory(status=current)
    if new in TRANSITIONS[current]:
        change_status(order, new)
        assert order.status == new
        assert (order.paid_at is not None) is (new == Status.PAID)
    else:
        with pytest.raises(OrderError):
            change_status(order, new)
        assert not order.history.exists()
    order.refresh_from_db()
    assert order.status == (new if new in TRANSITIONS[current] else current)


def test_payment_that_arrives_during_cancellation_wins(user, book):
    order = buy(user, book)
    change_status(Order.objects.get(pk=order.pk), Status.PAID)
    with pytest.raises(OrderError):
        cancel_order(order, user, allow_paid=True)  # ``order`` still looks unpaid here
    order.refresh_from_db()
    assert (order.status, stock(book)) == (Status.PAID, 4)


# Stripe


@pytest.mark.parametrize("session_status, cancelled, expired", [
    ("open", True, True), ("expired", True, False), ("complete", False, False),
])
def test_cancel_closes_the_payment_first(stripe_settings, session_status, cancelled, expired):
    order = OrderFactory(stripe_session_id="cs_1")
    with stripe_session(session_status), patch("stripe.checkout.Session.expire") as expire:
        if cancelled:
            cancel_order(order)
        else:
            with pytest.raises(OrderError):
                cancel_order(order)
    assert expire.called is expired
    order.refresh_from_db()
    assert (order.status == Status.CANCELLED) is cancelled


@pytest.mark.parametrize("key", ["", "sk_test_x"])
def test_cancel_is_refused_when_stripe_is_unavailable(settings, key):
    settings.STRIPE_SECRET_KEY = key
    order = OrderFactory(stripe_session_id="cs_1")
    with patch("stripe.checkout.Session.retrieve", side_effect=stripe.APIConnectionError("down")):
        with pytest.raises(OrderError):
            cancel_order(order)
    order.refresh_from_db()
    assert order.status == Status.NEW


def test_expired_session_event_cancels_only_unpaid_order(stripe_settings, user, book):
    order = buy(user, book)
    Order.objects.filter(pk=order.pk).update(stripe_session_id="cs_1")
    paid = PaidOrderFactory(stripe_session_id="cs_2")
    for session_id in ("cs_1", "cs_1", "cs_2", "cs_unknown"):
        assert send_event("checkout.session.expired", id=session_id).status_code == 200
    order.refresh_from_db()
    paid.refresh_from_db()
    assert (order.status, paid.status, stock(book)) == (Status.CANCELLED, Status.PAID, 5)
    assert order.history.last().note == "The payment period has expired"


def test_paid_event_sets_status_once_and_reports_cancelled_order(stripe_settings, caplog):
    order = OrderFactory(stripe_session_id="cs_1")
    cancelled = OrderFactory(stripe_session_id="cs_2", status=Status.CANCELLED)
    for session_id in ("cs_1", "cs_1", "cs_2"):
        send_event("checkout.session.completed", id=session_id, payment_status="paid", currency="uah",
                   amount_total=0)
    assert statuses(order) == ["paid"]
    cancelled.refresh_from_db()
    assert cancelled.status == Status.CANCELLED
    assert "refunding" in caplog.text


def test_paying_for_a_cancelled_order_does_not_open_stripe(auth_client, user, stripe_settings):
    order = OrderFactory(user=user, status=Status.CANCELLED)
    with patch("stripe.checkout.Session.create") as create:
        auth_client.post(reverse("catalog:order_pay", args=[order.pk]))
    create.assert_not_called()


def test_session_created_while_order_was_cancelled_is_closed(auth_client, user, stripe_settings):
    order = OrderFactory(user=user)
    OrderItemFactory(order=order)

    def create(**kwargs):
        cancel_order(Order.objects.get(pk=order.pk))
        return SimpleNamespace(id="cs_late", url="https://checkout.stripe.com/x", status="open")

    with patch("stripe.checkout.Session.create", side_effect=create), \
            patch("stripe.checkout.Session.expire") as expire:
        response = auth_client.post(reverse("catalog:order_pay", args=[order.pk]))
    assert response.url == reverse("catalog:order_detail", args=[order.pk])
    assert expire.call_args.args == ("cs_late",)


def test_command_cancels_only_old_unpaid_orders(user, book, settings):
    settings.ORDER_RESERVATION_HOURS = 24
    old = buy(user, book, 2)
    paid, stuck = PaidOrderFactory(), OrderFactory(stripe_session_id="cs_1")  # no Stripe key: cannot be closed
    Order.objects.update(created_at=timezone.now() - timedelta(hours=25))
    fresh = OrderFactory()
    settings.STRIPE_SECRET_KEY = ""
    call_command("cancel_expired_orders")
    result = {order.pk: order.status for order in Order.objects.all()}
    assert result == {old.pk: "cancelled", paid.pk: "paid", stuck.pk: "new", fresh.pk: "new"}
    assert stock(book) == 5


# Website, API, admin


def test_customer_cancels_on_the_site(auth_client, user, book):
    order = buy(user, book)
    detail, cancel = (reverse(f"catalog:order_{name}", args=[order.pk]) for name in ("detail", "cancel"))
    assert cancel in auth_client.get(detail).content.decode()
    page = auth_client.post(cancel, follow=True).content.decode()
    assert "Замовлення скасовано." in page and "Скасовано" in page and cancel not in page
    assert stock(book) == 5
    assert auth_client.get(cancel).status_code == 405


def test_customer_cannot_cancel_paid_or_foreign_order(auth_client, user):
    paid, foreign = PaidOrderFactory(user=user), OrderFactory()
    page = auth_client.post(reverse("catalog:order_cancel", args=[paid.pk]), follow=True).content.decode()
    assert "може скасувати лише магазин" in page
    assert auth_client.post(reverse("catalog:order_cancel", args=[foreign.pk])).status_code == 404
    assert set(Order.objects.values_list("status", flat=True)) == {"paid", "new"}


def test_api_lifecycle_and_permissions(user, book):
    order = buy(user, book)
    url, owner, staff = f"{ORDERS}{order.pk}/", api_for(user), api_for(AdminFactory())
    assert owner.patch(url, {"status": "delivered"}).data["status"] == "new"
    assert staff.post(f"{url}ship/").status_code == 409
    change_status(order, Status.PAID)
    assert owner.post(f"{url}cancel/").status_code == 409
    assert owner.post(f"{url}ship/").status_code == 403
    assert api_for(UserFactory()).post(f"{url}cancel/").status_code == 404
    assert staff.post(f"{url}ship/").data["status"] == "shipped"
    assert staff.post(f"{url}cancel/").status_code == 409
    data = staff.post(f"{url}deliver/").data
    assert [entry["status"] for entry in data["history"]] == ["new", "paid", "shipped", "delivered"]
    assert owner.get(ORDERS, {"status": "delivered"}).data["count"] == 1
    assert owner.get(ORDERS, {"status": "new"}).data["count"] == 0


def test_api_staff_cancels_paid_order_and_delete_returns_stock(user, book):
    order = buy(user, book, 2)
    change_status(order, Status.PAID)
    assert api_for(AdminFactory()).post(f"{ORDERS}{order.pk}/cancel/").data["status"] == "cancelled"
    assert stock(book) == 5
    fresh = buy(user, book, 2)
    assert api_for(user).delete(f"{ORDERS}{fresh.pk}/").status_code == 204
    assert stock(book) == 5


def test_admin_actions(client, user, book):
    order, unpaid = buy(user, book), OrderFactory()
    change_status(order, Status.PAID)
    admin = UserFactory(is_staff=True, is_superuser=True)
    client.force_login(admin)
    url = reverse("admin:catalog_order_changelist")

    def run(action, *orders):
        data = {"action": action, "_selected_action": [str(item.pk) for item in orders]}
        page = client.post(url, data, follow=True).content.decode()
        order.refresh_from_db()
        return page

    page = run("mark_shipped", order, unpaid)
    assert order.status == Status.SHIPPED and order.history.last().user == admin
    assert "Оновлено замовлень: 1." in page and str(unpaid.pk) in page
    run("mark_delivered", order)
    assert order.status == Status.DELIVERED
    charged = OrderItemFactory(order=PaidOrderFactory(stripe_session_id="cs_1")).order
    assert "грн буде повернено автоматично" in run("cancel_orders", charged)
    assert "Stripe" not in run("cancel_orders", PaidOrderFactory())  # paid by a demo card
    for path in (reverse("admin:catalog_order_change", args=[order.pk]), "/admin/catalog/stockmovement/",
                 reverse("admin:catalog_order_change", args=[charged.pk]), "/admin/catalog/refund/"):
        assert client.get(path).status_code == 200


def test_admin_viewer_opens_book_and_has_no_order_actions(client, book):
    viewer = StaffFactory()
    viewer.user_permissions.add(*Permission.objects.filter(codename__in=["view_book", "view_order"]))
    client.force_login(viewer)
    assert client.get(f"/admin/catalog/book/{book.pk}/change/").status_code == 200
    OrderFactory()
    assert "mark_shipped" not in client.get("/admin/catalog/order/").content.decode()


def test_admin_list_editing_keeps_sold_copies(client, user, book):
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    url = "/admin/catalog/book/"
    assert 'name="initial-form-0-stock"' in client.get(url).content.decode()
    buy(user, book, 2)
    client.post(url, {
        "form-TOTAL_FORMS": 1, "form-INITIAL_FORMS": 1, "form-0-id": book.pk, "form-0-price": "50.00",
        "form-0-stock": 5, "initial-form-0-stock": 5, "_save": "1",
    })
    book.refresh_from_db()
    assert (str(book.price), book.stock) == ("50.00", 3)


# Real concurrency and migration


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("copies", [1, 3])
def test_parallel_buyers_never_oversell(copies):
    book, buyers, barrier = BookFactory(stock=copies), UserFactory.create_batch(6), Barrier(6)
    clients = []
    for buyer in buyers:
        client = Client()
        client.force_login(buyer)
        client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 1})
        clients.append(client)

    def checkout(client):
        try:
            barrier.wait(timeout=10)
            return client.post(reverse("catalog:checkout"), {"email": "a@b.com"}).status_code
        finally:
            connection.close()

    with ThreadPoolExecutor(6) as pool:
        assert set(pool.map(checkout, clients)) == {302}
    assert (Order.objects.count(), stock(book)) == (copies, 0)


@pytest.mark.django_db(transaction=True)
def test_migration_sets_status_of_old_orders():
    before = [("catalog", "0007_remove_book_author")]
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    user = UserFactory()
    try:
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        old_order = executor.loader.project_state(before).apps.get_model("catalog", "Order")
        paid_at = timezone.now() + timedelta(minutes=5)
        paid = old_order.objects.create(user_id=user.pk, email="a@b.com", paid_at=paid_at)
        unpaid = old_order.objects.create(user_id=user.pk, email="a@b.com")
        MigrationExecutor(connection).migrate(latest)
        paid, unpaid = Order.objects.get(pk=paid.pk), Order.objects.get(pk=unpaid.pk)
        assert (paid.status, statuses(paid)) == ("paid", ["new", "paid"])
        assert paid.history.last().created_at == paid_at
        assert (unpaid.status, statuses(unpaid)) == ("new", ["new"])
    finally:
        MigrationExecutor(connection).migrate(latest)
