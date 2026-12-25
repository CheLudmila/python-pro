"""E-books: the cart, orders without delivery, the paid download and what happens to mixed orders."""

from decimal import Decimal as D

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework.test import APIClient

from catalog.cart import UserCart
from catalog.checkout import place_order
from catalog.ebooks import library
from catalog.models import Book, CartItem, Order, OrderItem, ReturnRequest, Review, StockMovement
from catalog.orders import OrderError, cancel_order, change_status
from catalog.pricing import CheckoutError, make_quote
from catalog.returns import can_return, create_return, returnable_items

from .factories import (
    TEST_PASSWORD, AdminFactory, BookFactory, DeliveryMethodFactory, EbookFactory, LoyaltyTierFactory,
    OrderItemFactory, PaidOrderFactory, PromotionFactory, StaffFactory, UserFactory,
)

pytestmark = pytest.mark.django_db
Status = Order.Status
CART, ITEMS, ORDERS = reverse("catalog:cart"), "/api/v1/cart/items/", "/api/v1/orders/"
EBOOK = {"format": "ebook", "quantity": 1}


@pytest.fixture
def ebook(db):
    return EbookFactory(title="Кобзар", title_en="Kobzar", stock=3)


@pytest.fixture
def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def add(client, book, **data):
    return client.post(reverse("catalog:cart_add", args=[book.pk]), EBOOK | data, follow=True).content.decode()


def ordered(user, *ebooks, paper=(), paid=True, **choices):
    cart = UserCart(user)
    for book in ebooks:
        cart.add(book, electronic=True)
    for book in paper:
        cart.add(book)
    order = place_order(user, "a@b.com", **choices)
    if paid:
        change_status(order, Status.PAID, user=user)
    return order


def link(order):
    return reverse("catalog:ebook_download", args=[order.pk, order.items.get(electronic=True).pk])


def test_from_the_book_page_to_the_file(auth_client, user, ebook, settings, django_capture_on_commit_callbacks):
    settings.DEMO_PAYMENT = True
    DeliveryMethodFactory()
    page = reverse("catalog:book_detail", args=[ebook.pk])
    assert "Додати електронну книгу в кошик" in auth_client.get(page).content.decode()
    html = add(auth_client, ebook)
    assert "Електронна книга" in html and "60,00" in html and 'name="delivery_method"' not in html
    with django_capture_on_commit_callbacks(execute=True):
        html = auth_client.post(reverse("catalog:checkout"), {"email": "a@b.com"}, follow=True).content.decode()
    order = Order.objects.get()
    assert (order.total, order.delivery_method) == (D("60.00"), None)
    assert "після оплати" in html and link(order) not in html
    assert auth_client.get(link(order)).status_code == 404

    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        change_status(order, Status.PAID, user=user)
    assert order.status == Status.DELIVERED and order.paid_at
    assert [entry.status for entry in order.history.all()] == [Status.NEW, Status.PAID, Status.DELIVERED]
    message, = mail.outbox
    assert "Завантажити електронні книги" in message.body and "Кобзар (електронна) × 1" in message.body
    assert link(order) in auth_client.get(reverse("catalog:order_detail", args=[order.pk])).content.decode()
    assert link(order) in auth_client.get(reverse("accounts:ebooks")).content.decode()
    response = auth_client.get(link(order))
    assert b"".join(response.streaming_content) == b"Book 1"
    assert "attachment" in response["Content-Disposition"] and "no-store" in response["Cache-Control"]
    assert "Ви вже купили" in auth_client.get(page).content.decode()
    ebook.refresh_from_db()
    assert ebook.stock == 3 and not StockMovement.objects.exists()


def test_nobody_else_gets_the_file(client, user, ebook):
    order = ordered(user, ebook)
    url = link(order)
    assert client.get(url).url.startswith(reverse("accounts:login"))
    for stranger in (UserFactory(), AdminFactory()):
        client.force_login(stranger)
        assert client.get(url).status_code == 404
        api = APIClient()
        api.force_authenticate(stranger)
        assert api.get(f"{ORDERS}{order.pk}/ebooks/{order.items.get().pk}/").status_code == 404
    assert client.get(f"/media/{ebook.ebook_file.name}").status_code == 404


def test_a_paper_item_and_a_foreign_item_have_no_file(auth_client, user, ebook):
    order = ordered(user, ebook, paper=[BookFactory()])
    other = ordered(UserFactory(), ebook)
    for item in (order.items.get(electronic=False), other.items.get()):
        assert auth_client.get(reverse("catalog:ebook_download", args=[order.pk, item.pk])).status_code == 404


@pytest.mark.parametrize("status, code", [
    (Status.NEW, 404), (Status.PAID, 200), (Status.SHIPPED, 200), (Status.DELIVERED, 200), (Status.CANCELLED, 404),
])
def test_the_file_needs_a_paid_order(auth_client, user, ebook, status, code):
    order = PaidOrderFactory(user=user, status=status)
    OrderItemFactory(order=order, book=ebook, electronic=True)
    assert auth_client.get(link(order)).status_code == code


def test_file_survives_the_book_and_follows_a_correction(auth_client, user, ebook):
    order = ordered(user, ebook)
    book = Book.objects.get(pk=ebook.pk)
    book.ebook_file.save("fixed.txt", SimpleUploadedFile("fixed.txt", b"Fixed"))
    assert b"".join(auth_client.get(link(order)).streaming_content) == b"Fixed"
    book.delete()
    assert b"".join(auth_client.get(link(order)).streaming_content) == b"Book 1"
    assert "Кобзар" in auth_client.get(reverse("accounts:ebooks")).content.decode()


def test_a_lost_file_is_not_found(auth_client, user, ebook):
    order = ordered(user, ebook)
    ebook.ebook_file.storage.delete(ebook.ebook_file.name)
    assert auth_client.get(link(order)).status_code == 404


# The cart


def test_paper_and_ebook_are_different_rows(auth_client, user, ebook):
    add(auth_client, ebook, format="", quantity=2)
    add(auth_client, ebook)
    add(auth_client, ebook)  # the second time changes nothing
    assert UserCart(user).quantities() == {(ebook.pk, False): 2, (ebook.pk, True): 1}
    assert "260,00" in auth_client.get(CART).content.decode()
    auth_client.post(reverse("catalog:cart_remove", args=[ebook.pk]), {"format": "ebook"})
    assert UserCart(user).quantities() == {(ebook.pk, False): 2}


def test_guest_cart_moves_to_the_user_without_owned_ebooks(client, user, ebook):
    ordered(user, ebook)
    new = EbookFactory(stock=0)
    for book in (ebook, new):
        assert "у кошику" in add(client, book)
    client.post(reverse("accounts:login"), {"username": user.username, "password": TEST_PASSWORD})
    assert UserCart(user).quantities() == {(new.pk, True): 1}


@pytest.mark.parametrize("paid", [True, False])
def test_the_same_ebook_is_not_bought_twice(auth_client, user, ebook, paid):
    order = ordered(user, ebook, paid=paid)
    assert "Ви вже купили або замовили" in add(auth_client, ebook)
    assert not UserCart(user).quantities()
    if not paid:
        cancel_order(order, user=user)
        assert "у кошику" in add(auth_client, ebook)


def test_wrong_requests(auth_client, user, ebook):
    paper = BookFactory()
    assert "не має електронного видання" in add(auth_client, paper)
    assert "Досить одного примірника" in add(auth_client, ebook, quantity=2)
    add(auth_client, ebook)
    auth_client.post(reverse("catalog:cart_update", args=[ebook.pk]), EBOOK | {"quantity": 5})
    assert UserCart(user).quantities() == {(ebook.pk, True): 1}
    with pytest.raises(IntegrityError), transaction.atomic():
        CartItem.objects.update(quantity=2)


def test_ebook_taken_off_sale_blocks_the_order(auth_client, user, ebook):
    add(auth_client, ebook)
    Book.objects.filter(pk=ebook.pk).update(ebook_price=None)
    html = auth_client.get(CART).content.decode()
    assert "не продається" in html and 'id="checkout"' not in html
    with pytest.raises(OrderError):
        place_order(user, "a@b.com")


# Money and delivery


def test_mixed_order_needs_delivery_and_ships(user, ebook):
    method = DeliveryMethodFactory(needs_address=False)
    with pytest.raises(CheckoutError):
        ordered(user, ebook, paper=[ebook])
    UserCart(user).clear()
    order = ordered(user, ebook, paper=[ebook], delivery_method=method)
    assert (order.total, order.status) == (D("240.00"), Status.PAID)
    assert Book.objects.get(pk=ebook.pk).stock == 2
    assert library(user).count() == 1
    cancel_order(order, allow_paid=True)
    assert Book.objects.get(pk=ebook.pk).stock == 3
    assert not library(user).exists()


def test_free_delivery_counts_paper_books_only():
    method = DeliveryMethodFactory(free_from=D("150"))
    book = Book(price=D("100"), ebook_price=D("60"), ebook_file="ebooks/x.txt")
    assert make_quote([(book, 1), (book.edition(True), 1)], method).delivery == D("80.00")
    assert make_quote([(book, 2), (book.edition(True), 1)], method).delivery == 0


def test_discounts_work_for_ebooks(user, ebook):
    LoyaltyTierFactory(min_total=D("50"), percent=10)
    PromotionFactory(percent=20, books=[ebook])
    other = EbookFactory(ebook_price=D("50"))
    assert ordered(user, ebook).total == D("48.00")
    LoyaltyTierFactory(min_total=D("40"), percent=5)
    assert ordered(user, other).total == D("47.50")


def test_returns_refund_only_the_paper_book(user, ebook):
    LoyaltyTierFactory(min_total=D("1"), percent=10)
    PaidOrderFactory(user=user)
    first = ordered(user, EbookFactory())
    assert not can_return(first)
    with pytest.raises(OrderError, match="Електронні книги не повертаються"):
        create_return(first, "damaged", {first.items.get().pk: 1})
    order = ordered(user, ebook, paper=[ebook])
    for status in (Status.SHIPPED, Status.DELIVERED):
        change_status(order, status)
    paper = order.items.get(electronic=False)
    assert returnable_items(order) == [(paper, 1)]
    with pytest.raises(CheckoutError):
        create_return(order, "damaged", {order.items.get(electronic=True).pk: 1})
    assert create_return(order, ReturnRequest.Reason.DAMAGED, {paper.pk: 1}).refund == D("90.00")


def test_ebook_buyer_may_review(user, ebook):
    ordered(user, ebook)
    assert Review.allowed(user, ebook)


def test_free_ebook_is_ready_at_once(user):
    order = ordered(user, EbookFactory(ebook_price=D("0")), paid=False)
    assert order.status == Status.DELIVERED and library(user).count() == 1


# Editors, the catalog and the API


def test_price_and_file_go_together():
    book = BookFactory(ebook_price=D("10"))
    with pytest.raises(ValidationError, match="і ціну, і файл"):
        book.full_clean()


def test_editor_adds_checks_and_reads_the_file(client, editor, book):
    client.force_login(editor)
    url = reverse("catalog:book_update", args=[book.pk])
    data = {
        "title": book.title, "authors": [book.authors.get().pk], "category": book.category_id, "price": "42.50",
        "stock": 5, "initial-stock": 5, "ebook_price": "20",
    }
    assert "і ціну, і файл" in client.post(url, data).content.decode()
    bad = client.post(url, data | {"ebook_file": SimpleUploadedFile("virus.exe", b"x")})
    assert bad.status_code == 200 and "text-danger" in bad.content.decode()
    assert client.post(url, data | {"ebook_file": SimpleUploadedFile("b.epub", b"text")}).status_code == 302
    book.refresh_from_db()
    assert book.has_ebook and book.ebook_file.url in client.get(url).content.decode()
    assert b"".join(client.get(book.ebook_file.url).streaming_content) == b"text"
    client.force_login(StaffFactory())
    assert client.get(book.ebook_file.url).status_code == 403


def test_catalog_filter_and_card(client, ebook):
    BookFactory(title="Лише папір")
    html = client.get(reverse("catalog:book_list"), {"ebook": "on"}).content.decode()
    assert "Кобзар" in html and "Лише папір" not in html and "60,00" in html


def test_api_from_the_cart_to_the_file(api, user, ebook):
    DeliveryMethodFactory()
    row = {"book_id": ebook.pk, "electronic": True}
    assert "quantity" in api.post(ITEMS, row | {"quantity": 2}).data
    created = api.post(ITEMS, row)
    assert (created.status_code, created.data["total"], created.data["electronic"]) == (201, "60.00", True)
    assert api.post(ITEMS, row).data["id"] == created.data["id"]
    assert api.patch(f"{ITEMS}{created.data['id']}/", {"quantity": 2}).status_code == 400
    order = api.post(ORDERS, {"email": "a@b.com"}).data
    assert order["items"][0]["electronic"] and order["items"][0]["download"] is None
    change_status(Order.objects.get(), Status.PAID)
    order = api.get(f"{ORDERS}{order['id']}/").data
    assert order["status"] == "delivered"
    response = api.get(order["items"][0]["download"])
    assert b"".join(response.streaming_content) == b"Book 1"
    assert "book_id" in api.post(ITEMS, row).data
    assert "book_id" in api.post(ITEMS, {"book_id": BookFactory().pk, "electronic": True}).data


def test_api_books(ebook):
    BookFactory()
    api = APIClient()
    book, = api.get("/api/v1/books/", {"ebook": "true"}).data["results"]
    assert (book["ebook_price"], book["ebook_sale_price"], "ebook_file" in book) == ("60.00", "60.00", False)
    assert api.get("/api/v1/books/", {"ebook": "false"}).data["count"] == 1
    api.force_authenticate(AdminFactory())
    url = f"/api/v1/books/{ebook.pk}/"
    assert "ebook_price" in api.patch(url, {"ebook_price": None}, format="json").data
    assert api.patch(url, {"ebook_price": "55"}, format="json").data["ebook_price"] == "55.00"


def test_seed_adds_text_files_once():
    call_command("seed_demo", verbosity=0)
    books = Book.objects.with_ebook()
    assert books.count() == 26
    first = books.order_by("pk").first()
    assert first.ebook_file.read().decode().startswith("Книга 1\n")
    call_command("seed_demo", verbosity=0)
    assert Book.objects.get(pk=first.pk).ebook_file.name == first.ebook_file.name
    assert not OrderItem.objects.exists()
