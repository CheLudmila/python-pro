"""Sales, the loyalty discount and how they meet promo codes."""

from datetime import timedelta
from decimal import Decimal as D

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from catalog.checkout import place_order
from catalog.loyalty import loyalty_of, spent_by
from catalog.models import Book, LoyaltyTier, Order, OrderItem, Promotion, ReturnRequest
from catalog.orders import OrderError
from catalog.pricing import make_quote
from catalog.returns import change_return, create_return

from .factories import (
    BookFactory, CategoryFactory, DeliveredOrderFactory, LoyaltyTierFactory, OrderFactory, OrderItemFactory,
    PaidOrderFactory, PromoCodeFactory, PromotionFactory, StaffFactory, UserFactory,
)

pytestmark = pytest.mark.django_db
CART_URL, CHECKOUT = "/cart/", "/cart/checkout/"


def days(number):
    return timezone.now() + timedelta(days=number)


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def tiers(db):
    return [
        LoyaltyTierFactory(min_total=total, percent=percent)
        for total, percent in ((1000, 1), (2000, 2), (5000, 5), (10000, 10))
    ]


def bought(user, amount, **kwargs):
    order = PaidOrderFactory(user=user, **kwargs)
    OrderItemFactory(order=order, unit_price=D(amount))
    return order


# Sales


def test_sale_covers_its_books_and_categories_only():
    chosen, in_category, other = BookFactory(), BookFactory(), BookFactory()
    PromotionFactory(percent=20, books=[chosen], categories=[in_category.category])
    prices = {book.pk: book.sale_price for book in Book.objects.with_sale()}
    assert prices == {chosen.pk: D("80.00"), in_category.pk: D("80.00"), other.pk: D("100.00")}


@pytest.mark.parametrize("starts, ends, active, percent", [
    (None, None, True, 20), (-1, 1, True, 20), (1, None, True, 0), (None, -1, True, 0), (None, None, False, 0),
])
def test_sale_works_only_in_its_period(starts, ends, active, percent):
    book = BookFactory()
    PromotionFactory(
        books=[book], is_active=active, starts_at=starts and days(starts), ends_at=ends and days(ends),
    )
    assert Book.objects.with_sale().get().sale_percent == percent
    assert Book.objects.get().sale_percent == percent  # loaded without with_sale()


def test_sale_ends_exactly_at_its_last_moment(monkeypatch):
    moment = timezone.now()
    PromotionFactory(books=[BookFactory()], ends_at=moment)
    monkeypatch.setattr(timezone, "now", lambda: moment)
    assert Book.objects.with_sale().get().sale_percent == 0
    monkeypatch.setattr(timezone, "now", lambda: moment - timedelta(microseconds=1))
    assert Book.objects.with_sale().get().sale_percent == 20


def test_largest_of_several_sales_wins_and_the_book_is_not_repeated():
    book = BookFactory()
    for percent in (10, 30, 20):
        PromotionFactory(percent=percent, books=[book], categories=[book.category])
    assert [item.sale_percent for item in Book.objects.with_sale()] == [30]


@pytest.mark.parametrize("price, percent, result", [("99.99", 50, "50.00"), ("0.01", 90, "0.00"), ("0", 20, "0.00")])
def test_sale_price_is_rounded_half_up_the_same_in_python_and_the_database(price, percent, result):
    PromotionFactory(percent=percent, books=[BookFactory(price=D(price))])
    book = Book.objects.with_sale().get()
    assert (book.sale_price, D(str(book.final_price)).quantize(D("0.01"))) == (D(result), D(result))


@pytest.mark.parametrize("fields", [{"percent": 0}, {"percent": 91}, {"starts_at": days(2), "ends_at": days(1)}])
def test_wrong_sales_are_refused(fields):
    promotion = PromotionFactory.build(**fields)
    with pytest.raises(ValidationError):
        promotion.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        promotion.save()


def test_catalog_shows_filters_and_sorts_by_the_sale_price(client):
    BookFactory(title="Дешева", price=D("90"))
    PromotionFactory(name="Розпродаж", percent=20, books=[BookFactory(title="Акційна", price=D("100"))])

    def titles(**params):
        return [book.title for book in client.get("/", params).context["books"]]

    assert titles(sort="price") == ["Акційна", "Дешева"] and titles(sort="-price") == ["Дешева", "Акційна"]
    assert titles(price_max="80") == ["Акційна"] and titles(price_min="80.01") == ["Дешева"]
    assert titles(on_sale="on") == ["Акційна"]
    html = client.get("/").content.decode()
    assert "80,00 грн" in html and "100,00</s>" in html and "−20%" in html
    assert "?on_sale=on" in html


def test_menu_has_no_sale_link_without_running_sales(client):
    PromotionFactory(ends_at=days(-1))
    assert "?on_sale=on" not in client.get("/").content.decode()


def test_book_page_names_the_sale_and_its_end(client):
    book = BookFactory()
    PromotionFactory(name="Зимовий розпродаж", name_en="Winter sale", books=[book], ends_at=days(3))
    url = reverse("catalog:book_detail", args=[book.pk])
    assert "Зимовий розпродаж · до " in client.get(url).content.decode()
    assert "Winter sale · until " in client.get(url, headers={"accept-language": "en"}).content.decode()


def test_order_keeps_the_sale_price(user, client):
    book = BookFactory()
    promotion = PromotionFactory(percent=20, books=[book])
    api_for(user).post("/api/v1/cart/items/", {"book_id": book.pk, "quantity": 2})
    order = place_order(user, "a@b.com")
    promotion.delete()
    assert (order.items.get().unit_price, order.goods_total, order.discount) == (D("80.00"), D("160.00"), 0)


# The loyalty discount


@pytest.mark.parametrize("spent, percent, left", [
    ("999.99", 0, "0.01"), ("1000", 1, "1000"), ("1999.99", 1, "0.01"), ("2000", 2, "3000"),
    ("5000", 5, "5000"), ("9999.99", 5, "0.01"), ("10000", 10, None), ("50000", 10, None),
])
def test_loyalty_tiers(user, tiers, spent, percent, left):
    bought(user, spent)
    loyalty = loyalty_of(user)
    assert (loyalty.percent, loyalty.left) == (percent, left and D(left))


def test_only_paid_and_kept_books_count_and_old_orders_do_not_expire(user):
    old = bought(user, "500", discount=D("50"), delivery_price=D("80"))
    Order.objects.filter(pk=old.pk).update(paid_at=days(-3000), created_at=days(-3000))
    bought(user, "1000", status=Order.Status.CANCELLED)
    bought(UserFactory(), "1000")
    OrderItemFactory(order=OrderFactory(user=user), unit_price=D("1000"))  # not paid yet
    assert spent_by(user) == D("450.00")


def test_returned_books_stop_counting_when_the_shop_receives_them(user):
    order = DeliveredOrderFactory(user=user)
    item = OrderItemFactory(order=order, quantity=3, unit_price=D("100"))
    request = create_return(order, ReturnRequest.Reason.CHANGED_MIND, {item.pk: 1})
    assert spent_by(user) == D("300.00")
    for status in (ReturnRequest.Status.APPROVED, ReturnRequest.Status.RECEIVED):
        change_return(request, status)
    assert spent_by(user) == D("200.00")


def test_shop_without_tiers_gives_no_discount(user):
    bought(user, "99999")
    assert (loyalty_of(user).percent, loyalty_of(user).next_tier) == (0, None)


def test_discount_page(auth_client, client, user, tiers):
    url = reverse("accounts:discount")
    assert client.get(url).status_code == 302
    bought(user, "1500")
    html = auth_client.get(url).content.decode()
    assert "1500,00 грн" in html and "Ще 500,00 грн до знижки 2%" in html and 'value="1500.00"' in html
    bought(user, "8500")
    assert "У вас найбільша знижка." in auth_client.get(url).content.decode()


def test_loyalty_api(user, tiers):
    bought(user, "2500")
    assert api_for(user).get("/api/v1/loyalty/").json() == {
        "spent": "2500.00", "percent": 2, "left": "2500.00", "next_tier": {"min_total": "5000.00", "percent": 5},
    }
    assert APIClient().get("/api/v1/loyalty/").status_code == 401


# Together


def on_sale(percent, **kwargs):
    book = BookFactory(**kwargs)
    PromotionFactory(percent=percent, books=[book])
    return Book.objects.with_sale().get(pk=book.pk)


@pytest.mark.parametrize("sale, loyalty, code, total, used", [
    (20, 10, None, "170.00", "loyalty"),  # 80 for the book on sale and 90 for the other one
    (5, 10, None, "180.00", "loyalty"),  # the sale is topped up to the loyalty percent, not added to it
    (20, 10, "15", "165.00", "promo"),  # 80 + 85
    (20, 10, "10", "170.00", "loyalty"),  # an equal promo code is not used up
    (20, 0, None, "180.00", None),
])
def test_every_book_gets_the_best_discount(sale, loyalty, code, total, used):
    rows = [(on_sale(sale), 1), (BookFactory(), 1)]
    promo = PromoCodeFactory(value=D(code)) if code else None
    quote = make_quote(rows, promo=promo, loyalty_percent=loyalty)
    assert quote.total == D(total)
    assert (quote.promo is not None, quote.loyalty_percent) == (used == "promo", loyalty if used == "loyalty" else 0)


def test_fixed_promo_code_does_not_reduce_books_on_sale():
    rows = [(on_sale(20), 1), (BookFactory(price=D("30")), 1)]
    promo = PromoCodeFactory(kind="fixed", value=D("50"))
    assert make_quote(rows, promo=promo).parts == (D("0.00"), D("30.00"))


def test_fixed_promo_code_is_divided_to_a_kopiyka():
    rows = [(BookFactory(price=D("33.33")), 1) for _ in range(3)]
    quote = make_quote(rows, promo=PromoCodeFactory(kind="fixed", value=D("10")))
    assert quote.discount == sum(quote.parts) == D("10.00") and quote.parts == (D("3.33"), D("3.33"), D("3.34"))


@pytest.fixture
def loyal_cart(auth_client, user, tiers):
    """A customer with 5% and one book for 100 in the cart."""
    bought(user, "5000")
    book = BookFactory()
    auth_client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 1})
    return book


def test_checkout_uses_the_loyalty_discount_and_saves_a_useless_promo_code(auth_client, user, loyal_cart):
    promo = PromoCodeFactory(value=D("5"))
    html = auth_client.get(CART_URL).content.decode()
    assert "Накопичувальна знижка 5%: −5,00 грн" in html and "<strong>95,00 грн</strong>" in html
    page = auth_client.post(CHECKOUT, {"email": "a@b.com", "promo_code": promo.code, "preview": "1"}).content.decode()
    assert "Промокод не використано" in page and "Накопичувальна знижка 5%" in page
    response = auth_client.post(CHECKOUT, {"email": "a@b.com", "promo_code": promo.code}, follow=True)
    order = Order.objects.get(status=Order.Status.NEW)
    assert (order.total, order.loyalty_percent, order.promo_code) == (D("95.00"), 5, None)
    assert not promo.orders.exists()
    page = response.content.decode()
    assert "Промокод не використано" in page and "Накопичувальна знижка 5%: −5,00 грн" in page


def test_better_promo_code_replaces_the_loyalty_discount(user, loyal_cart):
    order = place_order(user, "a@b.com", promo_code=PromoCodeFactory(value=D("7")).code)
    assert (order.total, order.loyalty_percent, order.promo_code_id is None) == (D("93.00"), 0, False)


def test_order_is_refused_if_the_sale_ended_while_the_cart_was_open(auth_client, user, loyal_cart):
    promotion = PromotionFactory(books=[loyal_cart])
    html = auth_client.get(CART_URL).content.decode()
    assert 'name="seen_goods" value="80.00"' in html
    promotion.delete()
    response = auth_client.post(CHECKOUT, {"email": "a@b.com", "seen_goods": "80.00"}, follow=True)
    assert "Ціни змінилися" in response.content.decode() and 'value="100.00"' in response.content.decode()
    with pytest.raises(OrderError):
        place_order(user, "a@b.com", seen_goods="80.00")
    assert not Order.objects.filter(status=Order.Status.NEW).exists()
    assert place_order(user, "a@b.com", seen_goods="100.00").total == D("95.00")


def test_refund_returns_what_was_paid_for_this_very_book(user):
    order = DeliveredOrderFactory(user=user, discount=D("10"), loyalty_percent=10)
    sale = OrderItemFactory(order=order, unit_price=D("80"))
    regular = OrderItemFactory(order=order, unit_price=D("100"))
    OrderItem.objects.filter(pk=regular.pk).update(discount=D("10"))
    first = create_return(order, ReturnRequest.Reason.CHANGED_MIND, {sale.pk: 1})
    assert first.refund == D("80.00")
    change_return(first, ReturnRequest.Status.APPROVED)
    assert create_return(order, ReturnRequest.Reason.CHANGED_MIND, {regular.pk: 1}).refund == D("90.00")


# API and staff


def test_books_api_shows_and_filters_sales():
    PromotionFactory(percent=20, books=[BookFactory(title="A")])
    BookFactory(title="B")
    api = APIClient()
    first, second = api.get("/api/v1/books/").json()["results"]
    assert (first["price"], first["sale_percent"], first["sale_price"]) == ("100.00", 20, "80.00")
    assert (second["sale_percent"], second["sale_price"]) == (0, "100.00")
    for query, titles in {"on_sale=true": ["A"], "on_sale=false": ["B"], "price_max=80": ["A"]}.items():
        assert [book["title"] for book in api.get(f"/api/v1/books/?{query}").json()["results"]] == titles


@pytest.mark.parametrize("url", ["/api/v1/cart/", "/api/v1/wishlist/"])
def test_sales_do_not_add_queries_for_every_book(user, url, django_assert_num_queries):
    api = api_for(user)

    def add():
        book = BookFactory()
        api.post("/api/v1/cart/items/", {"book_id": book.pk})
        api.post("/api/v1/wishlist/", {"book_id": book.pk})

    add()
    with CaptureQueriesContext(connection) as queries:
        api.get(url)
    for_one_book = len(queries)
    assert for_one_book
    add()
    with django_assert_num_queries(for_one_book):
        api.get(url)


def test_managers_run_sales_and_others_cannot(user):
    manager = StaffFactory()
    manager.groups.add(Group.objects.get(name="Order managers"))
    assert manager.has_perm("catalog.change_loyaltytier")
    data = {"name": "Sale", "percent": 20, "categories": [CategoryFactory().pk]}
    url = "/api/v1/promotions/"
    assert api_for(manager).post(url, data, format="json").status_code == 201
    wrong = {**data, "name": "Wrong", "starts_at": days(2).isoformat(), "ends_at": days(1).isoformat()}
    assert "ends_at" in api_for(manager).post(url, wrong, format="json").json()
    assert "percent" in api_for(manager).post(url, {**data, "percent": 91}, format="json").json()
    assert api_for(user).get(url).status_code == 403 and APIClient().get(url).status_code == 401


def test_demo_data_has_sales_and_tiers_and_keeps_the_changed_ones(capsys):
    call_command("seed_demo")
    assert dict(LoyaltyTier.objects.values_list("min_total", "percent")) == {1000: 1, 2000: 2, 5000: 5, 10000: 10}
    assert Book.objects.with_sale().filter(sale=20).count() == 27
    assert Book.objects.with_sale().filter(sale=30).count() == 1
    LoyaltyTier.objects.exclude(percent=1).delete()
    Promotion.objects.update(percent=50)
    call_command("seed_demo")
    assert LoyaltyTier.objects.count() == 1 and set(Promotion.objects.values_list("percent", flat=True)) == {50}
