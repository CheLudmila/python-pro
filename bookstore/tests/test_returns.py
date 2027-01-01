"""Returns: the buyer's request, the decision of the manager, receiving the books and the refund."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal as D
from threading import Barrier

import pytest
from django.contrib.auth.models import Group
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from catalog.models import Book, Order, ReturnRequest, StockMovement
from catalog.orders import OrderError, change_status
from catalog.returns import change_return, create_return, return_deadline, returnable_items

from .factories import (
    AdminFactory, BookFactory, DeliveredOrderFactory, OrderItemFactory, PaidOrderFactory, StaffFactory, UserFactory,
)

pytestmark = pytest.mark.django_db
Status, Reason = ReturnRequest.Status, ReturnRequest.Reason
RETURNS = "/api/v1/returns/"


def member(group):
    user = StaffFactory()
    user.groups.add(Group.objects.get(name=group))
    return user


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def order(user):
    """Three copies for 100 and one for 50, paid 315 after the discount, plus the delivery."""
    order = DeliveredOrderFactory(user=user, discount=D("35"), delivery_price=D("80"))
    OrderItemFactory(order=order, book=BookFactory(title="Кобзар", stock=1), quantity=3, unit_price=D("100"))
    OrderItemFactory(order=order, book=BookFactory(title="Захар Беркут", stock=0), quantity=1, unit_price=D("50"))
    return order


@pytest.fixture
def items(order):
    return list(order.items.order_by("pk"))


def form_url(order):
    return reverse("catalog:return_create", args=[order.pk])


# The whole way on the website


def test_buyer_manager_and_warehouse_on_the_site(client, user, order, items):
    client.force_login(user)
    page = reverse("catalog:order_detail", args=[order.pk])
    assert form_url(order) in client.get(page).content.decode()
    html = client.post(form_url(order), {
        f"item_{items[0].pk}": 2, "reason": "wrong", "comment": "Інша книга",
    }, follow=True).content.decode()
    assert "Заявку на повернення надіслано" in html and "180,00" in html and form_url(order) not in html
    item = order.returns.get()

    manager, warehouse = member("Order managers"), member("Warehouse")
    detail = reverse("catalog:return_detail", args=[item.pk])
    approve, receive = (reverse(f"catalog:return_{name}", args=[item.pk]) for name in ("approve", "receive"))
    client.force_login(warehouse)
    assert approve not in client.get(detail).content.decode()
    assert client.post(approve).status_code == 403
    client.force_login(manager)
    assert approve in client.get(detail).content.decode()
    assert "Схвалено" in client.post(approve, {"answer": "Чекаємо"}, follow=True).content.decode()
    assert receive not in client.get(detail).content.decode()
    assert client.post(receive).status_code == 403
    client.force_login(warehouse)
    assert "Книги отримано" in client.post(receive, follow=True).content.decode()

    item.refresh_from_db()
    assert (item.status, item.decided_by, item.received_by) == (Status.RECEIVED, manager, warehouse)
    assert Book.objects.get(title="Кобзар").stock == 3
    movement = StockMovement.objects.get(reason="return")
    assert (movement.change, movement.order) == (2, order)
    client.force_login(user)
    html = client.get(page).content.decode()
    assert "Чекаємо" in html and form_url(order) in html  # the other copies can still be returned


def test_site_form_errors(auth_client, order, items):
    def errors(**fields):
        return auth_client.post(form_url(order), {"reason": "wrong"} | fields).content.decode()

    first = f"item_{items[0].pk}"
    assert "Виберіть щонайменше одну книгу" in errors()
    for reason in ("changed_mind", "other"):  # books of good quality are not taken back
        assert "text-danger" in errors(**{first: 1, "reason": reason, "comment": "Не сподобалась"})
    assert "text-danger" in errors(**{first: 4})
    assert "text-danger" in errors(**{first: -1})
    assert "text-danger" in errors(**{first: 1, "reason": "bad"})
    assert not order.returns.exists()


def test_staff_list_and_filter(client, order, items):
    item = create_return(order, Reason.WRONG, {items[0].pk: 1})
    url, detail = reverse("catalog:return_list"), reverse("catalog:return_detail", args=[item.pk])
    client.force_login(member("Order managers"))
    assert url in client.get("/").content.decode()
    assert detail in client.get(url, {"status": "requested"}).content.decode()
    assert detail not in client.get(url, {"status": "received"}).content.decode()
    assert detail in client.get(url, {"status": "nonsense"}).content.decode()
    for user in (order.user, member("Catalog editors")):
        client.force_login(user)
        assert (client.get(url).status_code, client.get(detail).status_code) == (403, 403)
        assert url not in client.get("/").content.decode()


def test_admin_shows_returns_read_only(client, order, items):
    item = create_return(order, Reason.WRONG, {items[0].pk: 1})
    client.force_login(member("Warehouse"))
    html = client.get(reverse("admin:catalog_returnrequest_change", args=[item.pk])).content.decode()
    assert "Кобзар" in html and 'name="_save"' not in html


# When a return is possible


@pytest.mark.parametrize("today, allowed", [("2026-03-15", True), ("2026-03-16", False)])
def test_last_day_of_the_period(user, monkeypatch, today, allowed):
    # Shortly before midnight in Kyiv: the day of the delivery is the local one.
    delivered = datetime(2026, 3, 1, 23, 30, tzinfo=timezone.get_default_timezone())
    order = DeliveredOrderFactory(user=user, delivered=delivered)
    item = OrderItemFactory(order=order)
    assert str(return_deadline(order)) == "2026-03-15"
    real = timezone.localdate
    monkeypatch.setattr(
        "catalog.returns.timezone.localdate",
        lambda value=None: real(value) if value else datetime.fromisoformat(today).date(),
    )
    if allowed:
        create_return(order, Reason.WRONG, {item.pk: 1})
    else:
        with pytest.raises(OrderError, match="минув"):
            create_return(order, Reason.WRONG, {item.pk: 1})


def test_period_comes_from_the_settings(settings, user):
    order = DeliveredOrderFactory(user=user, delivered=timezone.now() - timedelta(days=20))
    item = OrderItemFactory(order=order)
    with pytest.raises(OrderError):
        create_return(order, Reason.WRONG, {item.pk: 1})
    settings.RETURN_DAYS = 30
    assert create_return(order, Reason.WRONG, {item.pk: 1}).status == Status.REQUESTED


def test_only_delivered_orders_are_returned(auth_client, user):
    order = PaidOrderFactory(user=user)
    item = OrderItemFactory(order=order)
    response = auth_client.get(form_url(order), follow=True)
    assert "лише доставлене замовлення" in response.content.decode()
    change_status(order, Order.Status.SHIPPED)
    data = {"order": str(order.pk), "reason": "wrong", "items": [{"order_item": item.pk, "quantity": 1}]}
    assert api_for(user).post(RETURNS, data, format="json").status_code == 409


def test_same_copies_are_not_returned_twice(order, items):
    first, second = items
    create_return(order, Reason.WRONG, {first.pk: 2})
    with pytest.raises(OrderError, match="уже розглядає"):  # also a repeated click on "Send"
        create_return(order, Reason.WRONG, {first.pk: 1})
    change_return(order.returns.get(), Status.APPROVED)
    assert returnable_items(order) == [(first, 1), (second, 1)]
    with pytest.raises(OrderError, match="більше примірників"):
        create_return(order, Reason.WRONG, {first.pk: 2})
    create_return(order, Reason.WRONG, {first.pk: 1, second.pk: 1})
    change_return(order.returns.first(), Status.APPROVED)
    with pytest.raises(OrderError, match="вже повернено"):
        create_return(order, Reason.WRONG, {first.pk: 1})


@pytest.mark.parametrize("status", [Status.REJECTED, Status.CANCELLED])
def test_closed_request_frees_the_books(order, items, status):
    item = create_return(order, Reason.WRONG, {items[0].pk: 3})
    change_return(item, status, answer="Сліди використання")
    assert returnable_items(order)[0] == (items[0], 3)
    assert Book.objects.get(title="Кобзар").stock == 1


# Money


def test_refund_keeps_the_discount_and_leaves_out_the_delivery(order, items):
    assert create_return(order, Reason.WRONG, {items[1].pk: 1}).refund == D("45.00")


def test_parts_add_up_to_the_paid_sum(user):
    order = DeliveredOrderFactory(user=user, discount=D("0.10"), delivery_price=D("50"))
    item = OrderItemFactory(order=order, quantity=3, unit_price=D("3.35"))
    refunds = []
    for _part in range(3):
        request = create_return(order, Reason.WRONG, {item.pk: 1})
        change_return(request, Status.APPROVED)
        refunds.append(request.refund)
    assert refunds == [D("3.32"), D("3.32"), D("3.31")] and sum(refunds) == D("9.95")


def test_order_paid_in_full_by_a_promo_code_refunds_nothing(user):
    order = DeliveredOrderFactory(user=user, discount=D("10"))
    item = OrderItemFactory(order=order, quantity=2, unit_price=D("5"))
    assert create_return(order, Reason.WRONG, {item.pk: 1}).refund == 0


def test_report_shows_refunds_of_received_books(client, order, items):
    manager = member("Order managers")
    item = create_return(order, Reason.WRONG, {items[0].pk: 1})
    change_return(item, Status.APPROVED)
    report = api_for(manager).get("/api/v1/reports/sales/").data
    assert (report["refunds"], report["net_revenue"]) == ("0.00", "395.00")
    change_return(item, Status.RECEIVED)
    report = api_for(manager).get("/api/v1/reports/sales/").data
    assert (report["revenue"], report["refunds"], report["net_revenue"]) == ("395.00", "90.00", "305.00")
    client.force_login(manager)
    url = reverse("catalog:sales_report")
    assert "305,00" in client.get(url).content.decode()
    assert "90.00" in client.get(url, {"format": "csv"}).content.decode()
    past = {"date_from": "2026-01-01", "date_to": "2026-01-31"}
    assert api_for(manager).get("/api/v1/reports/sales/", past).data["refunds"] == "0.00"


def test_old_reasons_are_refused_but_still_shown(client, user, order, items):
    for reason in (Reason.CHANGED_MIND, Reason.OTHER):
        with pytest.raises(OrderError):
            create_return(order, reason, {items[0].pk: 1}, "Коментар")
    item = create_return(order, Reason.WRONG, {items[0].pk: 1})
    ReturnRequest.objects.filter(pk=item.pk).update(reason=Reason.CHANGED_MIND)
    client.force_login(user)
    assert "Книга мені не підходить" in client.get(reverse("catalog:order_detail", args=[order.pk])).content.decode()


# Receiving


def test_damaged_books_do_not_go_back_on_sale(order, items):
    item = create_return(order, Reason.DAMAGED, {items[0].pk: 2})
    change_return(change_return(item, Status.APPROVED), Status.RECEIVED)
    assert Book.objects.get(title="Кобзар").stock == 1
    assert not StockMovement.objects.filter(reason="return").exists()


def test_book_deleted_from_the_catalog_can_be_returned(order, items):
    Book.objects.get(title="Кобзар").delete()
    item = create_return(order, Reason.WRONG, {items[0].pk: 1, items[1].pk: 1})
    change_return(change_return(item, Status.APPROVED), Status.RECEIVED)
    assert Book.objects.get(title="Захар Беркут").stock == 1


ALLOWED = {
    ("requested", "approved"), ("requested", "rejected"), ("requested", "cancelled"), ("approved", "received"),
}


@pytest.mark.parametrize("old", Status.values)
@pytest.mark.parametrize("new", Status.values)
def test_every_status_transition(order, items, old, new):
    item = create_return(order, Reason.WRONG, {items[0].pk: 1})
    ReturnRequest.objects.filter(pk=item.pk).update(status=old)
    if (old, new) in ALLOWED:
        assert change_return(item, new, answer="Так").status == new
    else:
        with pytest.raises(OrderError):
            change_return(item, new, answer="Так")
    assert Book.objects.get(title="Кобзар").stock == (2 if (old, new) == ("approved", "received") else 1)


# API


def test_api_return_from_request_to_stock(user, order, items):
    buyer, manager, warehouse = api_for(user), api_for(member("Order managers")), api_for(member("Warehouse"))
    data = {"order": str(order.pk), "reason": "wrong", "items": [{"order_item": items[0].pk, "quantity": 1}]}
    created = buyer.post(RETURNS, data, format="json")
    assert created.status_code == 201
    assert (created.data["status"], created.data["refund"]) == ("requested", "90.00")
    assert created.data["items"] == [{"order_item": items[0].pk, "title": "Кобзар", "quantity": 1}]
    assert buyer.post(RETURNS, data, format="json").status_code == 409
    url = f"{RETURNS}{created.data['id']}/"
    assert buyer.post(url + "approve/").status_code == 403
    assert warehouse.post(url + "approve/").status_code == 403
    assert manager.post(url + "receive/").status_code == 403
    assert warehouse.post(url + "receive/").status_code == 409  # not approved yet
    assert manager.post(url + "cancel/").status_code == 403  # only the buyer withdraws a request
    assert "answer" in manager.post(url + "reject/").data
    assert manager.post(url + "approve/").data["status"] == "approved"
    assert buyer.post(url + "cancel/").status_code == 409
    assert warehouse.post(url + "receive/").data["status"] == "received"
    assert manager.get(RETURNS, {"status": "received", "order": str(order.pk)}).data["count"] == 1


@pytest.mark.parametrize("change", [
    {"items": []}, {"items": [{"quantity": 1}]}, {"reason": "bad"}, {"reason": "other"}, {"reason": "changed_mind"},
    {"order": "x"},
    {"quantity": 0}, {"quantity": 4}, {"order_item": 0}, {"twice": True},
])
def test_api_rejects_a_wrong_request(user, order, items, change):
    row = {"order_item": items[0].pk, "quantity": 1}
    row |= {name: value for name, value in change.items() if name in row}
    data = {"order": str(order.pk), "reason": "wrong", "items": [row] * (2 if "twice" in change else 1)}
    data |= {name: value for name, value in change.items() if name in data}
    assert api_for(user).post(RETURNS, data, format="json").status_code == 400
    assert not order.returns.exists()


def test_strangers_have_no_access(client, order, items):
    stranger = UserFactory()
    data = {"order": str(order.pk), "reason": "wrong", "items": [{"order_item": items[0].pk, "quantity": 1}]}
    assert api_for(stranger).post(RETURNS, data, format="json").status_code == 400
    assert api_for(AdminFactory()).post(RETURNS, data, format="json").status_code == 400
    item = create_return(order, Reason.WRONG, {items[0].pk: 1})
    assert APIClient().get(RETURNS).status_code == 401
    assert api_for(stranger).get(f"{RETURNS}{item.pk}/").status_code == 404
    assert api_for(stranger).get(RETURNS).data["count"] == 0
    client.force_login(stranger)
    assert client.get(form_url(order)).status_code == 404
    cancel = reverse("catalog:return_cancel", args=[item.pk])
    assert client.post(cancel).status_code == 404
    client.force_login(order.user)
    assert client.get(cancel).status_code == 405
    assert "скасовано" in client.post(cancel, follow=True).content.decode()


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
def test_parallel_requests_create_one_return(user):
    order = DeliveredOrderFactory(user=user)
    item = OrderItemFactory(order=order, quantity=5)
    barrier = Barrier(5)

    def send(_number):
        try:
            barrier.wait()
            create_return(order, Reason.WRONG, {item.pk: 1})
            return True
        except OrderError:
            return False
        finally:
            connection.close()

    with ThreadPoolExecutor(5) as pool:
        assert sum(pool.map(send, range(5))) == 1
    assert order.returns.count() == 1


@pytest.mark.parametrize(("status", "shown"), [
    (Status.REQUESTED, True), (Status.APPROVED, True), (Status.REJECTED, False), (Status.CANCELLED, False),
])
def test_only_a_live_request_promises_money(client, order, items, status, shown):
    request = create_return(order, Reason.WRONG, {items[0].pk: 1})
    ReturnRequest.objects.filter(pk=request.pk).update(status=status, answer="Книга ціла")
    client.force_login(order.user)
    html = client.get(reverse("catalog:order_detail", args=[order.pk])).content.decode()
    assert ("До повернення" in html) is shown
    client.force_login(member("Order managers"))
    assert ("90,00" in client.get(reverse("catalog:return_list")).content.decode()) is shown
