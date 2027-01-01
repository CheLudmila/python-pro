"""E-mails about orders and returns, and "Notify me when available"."""

import io
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from smtplib import SMTPRecipientsRefused
from threading import Barrier
from unittest.mock import patch

import pytest
from django.core.mail import EmailMessage
from django.core.management import call_command
from django.db import connection
from django.urls import reverse
from django.utils import translation
from rest_framework.test import APIClient

from catalog.mail_console import EmailBackend
from catalog.models import Order, OrderStatusHistory, ReturnRequest, StockAlert, StockMovement
from catalog.orders import PAYMENT_EXPIRED, cancel_order, change_status
from catalog.returns import change_return, create_return
from catalog.stock_alerts import send_stock_alerts, subscribe

from .factories import (
    BookFactory, DeliveredOrderFactory, OrderFactory, OrderItemFactory, PaidOrderFactory, UserFactory,
)

pytestmark = pytest.mark.django_db
Status = Order.Status
ALERTS = "/api/v1/stock-alerts/"


@pytest.fixture
def committed(django_capture_on_commit_callbacks):
    """``with committed():`` runs what is sent after the commit."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture
def sold_out():
    return BookFactory(title="Кобзар", price=D("180"), stock=0)


def restock(book, stock=3):
    book.stock = stock
    book.save()


# Orders


def test_every_status_has_its_email(settings, committed, mailoutbox):
    settings.SITE_URL = "https://shop.example"
    order = OrderFactory(email="buyer@example.com", tracking_number="2045", delivery_price=D("50"))
    OrderItemFactory(order=order, title="Кобзар", quantity=2, unit_price=D("100"))
    for status in (Status.PAID, Status.SHIPPED, Status.DELIVERED):
        with committed():
            change_status(order, status)
    paid, shipped, delivered = mailoutbox
    assert [mail.subject for mail in mailoutbox] == [
        "Замовлення оплачено", "Замовлення відправлено", "Замовлення доставлено",
    ]
    assert all(mail.to == ["buyer@example.com"] for mail in mailoutbox)
    assert "250.00 грн" in paid.body and "Кобзар × 2" in paid.body
    assert f"https://shop.example/cart/orders/{order.pk}/" in paid.body
    assert "2045" in shipped.body and "2045" not in delivered.body
    assert "14 днів" in delivered.body


def test_cancellation_email_tells_the_reason_and_the_refund(committed, mailoutbox):
    unpaid, paid = OrderFactory(), PaidOrderFactory()
    OrderItemFactory(order=paid, quantity=1, unit_price=D("99"))
    with committed():
        cancel_order(unpaid, note=PAYMENT_EXPIRED)
        cancel_order(paid, allow_paid=True)
    expired, refunded, money = mailoutbox
    assert "Термін оплати минув" in expired.body and "поверне" not in expired.body
    assert "Магазин поверне 99.00 грн" in refunded.body and "Причина" not in refunded.body
    assert money.subject == "Гроші повернено" and "99.00 грн" in money.body


def test_email_uses_the_language_of_the_buyer(auth_client, book, committed, mailoutbox):
    auth_client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 1})
    with committed():
        auth_client.post(
            reverse("catalog:checkout"), {"email": "x@example.com"}, headers={"accept-language": "en"},
        )
    order = Order.objects.get()
    assert order.language == "en"
    with translation.override("uk"), committed():  # the employee works in Ukrainian
        change_status(order, Status.PAID)
    assert [mail.subject for mail in mailoutbox] == ["Order created", "Order paid"]
    assert "We have received the payment" in mailoutbox[1].body


def test_refused_change_sends_nothing(committed, mailoutbox):
    order = OrderFactory()
    with committed(), pytest.raises(Exception, match="не може"):
        change_status(order, Status.DELIVERED)
    assert mailoutbox == []


def test_mail_failure_does_not_undo_the_change(committed):
    order = OrderFactory()
    with patch("catalog.emails.send_mail", side_effect=ConnectionRefusedError), committed():
        change_status(order, Status.PAID)
    order.refresh_from_db()
    assert order.status == Status.PAID
    assert OrderStatusHistory.objects.filter(order=order, status=Status.PAID).exists()


def test_console_shows_readable_text():
    message = EmailMessage("Замовлення оплачено", "Сума: 250 ₴", to=["buyer@example.com"])
    for encoding, expected in (("utf-8", "Сума: 250 ₴"), ("cp1251", "Сума: 250 ?")):
        stream = io.TextIOWrapper(io.BytesIO(), encoding=encoding)
        EmailBackend(stream=stream).send_messages([message])
        stream.seek(0)
        printed = stream.read()
        assert "To: buyer@example.com" in printed and "Subject: Замовлення оплачено" in printed
        assert expected in printed


# Returns


def test_return_emails(committed, mailoutbox):
    order = DeliveredOrderFactory(email="buyer@example.com")
    item = OrderItemFactory(order=order, title="Кобзар", quantity=3, unit_price=D("100"))
    with committed():
        first = create_return(order, "wrong", {item.pk: 1})
    with committed():
        change_return(first, ReturnRequest.Status.REJECTED, answer="Є сліди читання")
    with committed():
        second = create_return(order, "wrong", {item.pk: 2})
    with committed():
        change_return(second, ReturnRequest.Status.APPROVED, answer="Надішліть поштою")
    with committed():
        change_return(second, ReturnRequest.Status.RECEIVED)
    assert [mail.subject for mail in mailoutbox] == [
        "Заявку на повернення отримано", "Повернення відхилено", "Заявку на повернення отримано",
        "Повернення схвалено", "Повернені книги отримано", "Гроші повернено",
    ]
    rejected, approved = mailoutbox[1].body, mailoutbox[3].body
    assert "Є сліди читання" in rejected and "Сума" not in rejected
    assert "Надішліть поштою" in approved and "200.00 грн" in approved and "Кобзар × 2" in approved


def test_own_cancellation_of_a_return_sends_nothing(committed, mailoutbox):
    order = DeliveredOrderFactory()
    request = create_return(order, "wrong", {OrderItemFactory(order=order).pk: 1})
    with committed():
        change_return(request, ReturnRequest.Status.CANCELLED)
    assert mailoutbox == []


# "Notify me when available"


def test_subscribe_on_the_site_and_get_one_email(auth_client, user, sold_out, committed, mailoutbox):
    page, url = (reverse(f"catalog:{name}", args=[sold_out.pk]) for name in ("book_detail", "stock_alert"))
    assert "Повідомити про наявність" in auth_client.get(page).content.decode()
    for _click in range(2):
        html = auth_client.post(url, {"add": 1}, follow=True).content.decode()
        assert user.email in html and "Не повідомляти" in html
    assert StockAlert.objects.count() == 1
    with committed():
        restock(sold_out)
    with committed():
        restock(sold_out, 0)
        restock(sold_out, 5)
    [mail] = mailoutbox
    assert (mail.subject, mail.to) == ("Знову в наявності: Кобзар", [user.email])
    assert "180.00 грн" in mail.body and page in mail.body
    assert url not in auth_client.get(page).content.decode()


def test_unsubscribe(auth_client, sold_out, committed, mailoutbox):
    url = reverse("catalog:stock_alert", args=[sold_out.pk])
    auth_client.post(url, {"add": 1})
    auth_client.post(url, {"add": 0})
    with committed():
        restock(sold_out)
    assert mailoutbox == []
    assert auth_client.get(url).status_code == 405


def test_guest_is_asked_to_log_in(client, sold_out):
    page, url = (reverse(f"catalog:{name}", args=[sold_out.pk]) for name in ("book_detail", "stock_alert"))
    html = client.get(page).content.decode()
    assert f"/accounts/login/?next={page}" in html and url not in html
    assert client.post(url, {"add": 1}).url.startswith("/accounts/login/")
    assert not StockAlert.objects.exists()


def test_who_cannot_subscribe(client, book):
    client.force_login(UserFactory())
    url = reverse("catalog:stock_alert", args=[book.pk])
    assert "вже є в наявності" in client.post(url, {"add": 1}, follow=True).content.decode()
    client.force_login(UserFactory(email=""))
    url = reverse("catalog:stock_alert", args=[BookFactory(stock=0).pk])
    assert "Спершу додайте" in client.post(url, {"add": 1}, follow=True).content.decode()
    assert not StockAlert.objects.exists()


@pytest.mark.parametrize("how", ["cancelled order", "return"])
def test_books_that_came_back_from_buyers_are_announced(user, sold_out, committed, mailoutbox, how):
    subscribe(user, sold_out)
    if how == "return":
        order = DeliveredOrderFactory()
        item = OrderItemFactory(order=order, book=sold_out)
        request = change_return(create_return(order, "wrong", {item.pk: 1}), ReturnRequest.Status.APPROVED)
        with committed():
            change_return(request, ReturnRequest.Status.RECEIVED)
    else:
        order = OrderFactory()
        StockMovement.objects.create(book=sold_out, order=order, change=-1, reason="order")
        with committed():
            cancel_order(order)
    assert [mail.to for mail in mailoutbox if "Знову" in mail.subject] == [[user.email]]


def test_failed_email_is_repeated_by_the_command(user, sold_out, committed, mailoutbox, capsys):
    with translation.override("en"):
        subscribe(user, sold_out)
    with patch("catalog.emails.send_mail", side_effect=ConnectionRefusedError), committed():
        restock(sold_out)
    assert StockAlert.objects.count() == 1
    for sent in (1, 0):
        call_command("send_stock_alerts")
        assert f"sent: {sent}." in capsys.readouterr().out
    assert [mail.subject for mail in mailoutbox] == ["Back in stock: Кобзар"]


def test_imported_movements_are_not_announced(user, sold_out, committed, mailoutbox):
    subscribe(user, sold_out)
    type(sold_out).objects.filter(pk=sold_out.pk).update(stock=1)
    movement = StockMovement(book=sold_out, change=1, reason="manual")
    with committed():
        movement.save_base(raw=True)  # the way ``loaddata`` saves
    assert mailoutbox == []


def test_one_bad_address_does_not_stop_the_others(sold_out):
    for _number in range(3):
        subscribe(UserFactory(), sold_out)
    restock(sold_out)
    with patch("catalog.emails.send_mail", side_effect=[SMTPRecipientsRefused({}), 1, 1]):
        assert send_stock_alerts() == 2
    assert StockAlert.objects.count() == 1


def test_blocked_user_and_other_books_get_nothing(user, sold_out, committed, mailoutbox):
    subscribe(user, BookFactory(stock=0))
    subscribe(UserFactory(is_active=False), sold_out)
    with committed():
        restock(sold_out)
    assert mailoutbox == [] and StockAlert.objects.count() == 2


def test_title_with_a_line_break_does_not_break_the_header(user, committed, mailoutbox):
    book = BookFactory(title="Кобзар\nBcc: x@example.com", stock=0)
    subscribe(user, book)
    with committed():
        restock(book)
    assert mailoutbox[0].subject == "Знову в наявності: Кобзар Bcc: x@example.com"
    assert mailoutbox[0].recipients() == [user.email]


def test_api_stock_alerts(user, book, sold_out):
    api, stranger = APIClient(), APIClient()
    assert api.get(ALERTS).status_code == 401
    api.force_authenticate(user)
    stranger.force_authenticate(UserFactory())
    created = api.post(ALERTS, {"book_id": sold_out.pk})
    assert created.status_code == 201 and created.data["book"]["title"] == "Кобзар"
    assert api.post(ALERTS, {"book_id": sold_out.pk}).data["id"] == created.data["id"]
    for wrong in ({"book_id": book.pk}, {"book_id": 0}, {}):
        assert "book_id" in api.post(ALERTS, wrong).data
    assert (api.get(ALERTS).data["count"], stranger.get(ALERTS).data["count"]) == (1, 0)
    url = f"{ALERTS}{created.data['id']}/"
    assert stranger.delete(url).status_code == 404
    assert api.delete(url).status_code == 204


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
def test_parallel_runs_send_one_email(user, mailoutbox):
    book = BookFactory(stock=0)
    subscribe(user, book)
    type(book).objects.filter(pk=book.pk).update(stock=1)
    barrier = Barrier(4)

    def run(_number):
        try:
            barrier.wait()
            return send_stock_alerts()
        finally:
            connection.close()

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(run, range(4))) == 1
    assert len(mailoutbox) == 1
