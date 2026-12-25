"""The first-order discount and bonuses: giving, spending, giving back, the cart, the account and the API."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from catalog import bonuses
from catalog.cart import UserCart
from catalog.checkout import _stripe_lines, place_order, quote_cart
from catalog.loyalty import spent_by
from catalog.models import Bonus, Order, Review
from catalog.orders import OrderError, cancel_order, change_status
from catalog.pricing import CheckoutError, make_quote
from catalog.returns import create_return

from .factories import (
    BookFactory, DeliveredOrderFactory, LoyaltyTierFactory, OrderFactory, OrderItemFactory, PromoCodeFactory,
    PromotionFactory, StaffFactory, UserFactory,
)

pytestmark = pytest.mark.django_db
API, PAGE, CART = "/api/v1/bonuses/", reverse("accounts:discount"), "/cart/"


@pytest.fixture
def first_order(settings):
    settings.FIRST_ORDER_PERCENT = 10


def give(user, amount=100, days=30, **fields):
    fields.setdefault("book", BookFactory())
    return Bonus.objects.create(
        user=user, kind="review", amount=amount, expires_at=timezone.now() + timedelta(days=days), **fields,
    )


def fill_cart(user, price=1000, **fields):
    book = BookFactory(price=D(price), **fields)
    UserCart(user).add(book, 1)
    return book


def order(user, **choices):
    return place_order(user, user.email, **choices)


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


# The first order


def test_first_order_discount_is_taken_after_the_others(user, first_order):
    LoyaltyTierFactory(min_total=0, percent=20)
    fill_cart(user)
    made = order(user)
    assert (made.base_discount, made.first_order_discount, made.total) == (D("200"), D("80"), D("720"))


def test_first_order_discount_is_added_to_a_sale(user, first_order):
    PromotionFactory(percent=20, books=[fill_cart(user)])
    assert quote_cart(user).total == D("720.00")


def test_only_the_first_order_gets_the_discount(user, first_order):
    fill_cart(user)
    first = order(user)
    fill_cart(user)
    assert quote_cart(user).first_order_discount == 0
    cancel_order(first)
    assert quote_cart(user).first_order_discount == D("100.00")


# Reviews


def test_review_gives_a_bonus_once_for_every_book(auth_client, user):
    item = OrderItemFactory(order=DeliveredOrderFactory(user=user))
    url = reverse("catalog:review_save", args=[item.book_id])
    page = auth_client.post(url, {"rating": 5}, follow=True).content.decode()
    assert "Ви отримали бонус: 100,00 грн." in page and bonuses.balance(user) == 100
    assert "Ви отримали бонус" not in auth_client.post(url, {"rating": 4}, follow=True).content.decode()
    auth_client.post(reverse("catalog:review_delete", args=[item.book_id]))
    assert bonuses.balance(user) == 0
    auth_client.post(url, {"rating": 3})
    assert bonuses.balance(user) == 100 and Bonus.objects.count() == 1


def test_no_bonus_without_a_received_book(auth_client):
    auth_client.post(reverse("catalog:review_save", args=[BookFactory().pk]), {"rating": 5})
    assert not Bonus.objects.exists()


def test_hidden_review_takes_the_bonus_back(user):
    book, moderator = BookFactory(), StaffFactory()
    moderator.user_permissions.add(*Permission.objects.filter(codename__in=["view_review", "change_review"]))
    review = Review.objects.create(user=user, book=book, rating=5)
    api = api_for(moderator)
    assert api.post(f"/api/v1/reviews/{review.pk}/hide/").status_code == 200
    assert bonuses.balance(user) == 0
    api.post(f"/api/v1/reviews/{review.pk}/show/")
    assert bonuses.balance(user) == 100


def test_bonus_outlives_the_book(user):
    book = BookFactory()
    Review.objects.create(user=user, book=book, rating=5)
    book.delete()
    assert bonuses.balance(user) == 100 and str(Bonus.objects.get()) == "За відгук"


def test_rule_can_be_turned_off(user, settings):
    settings.REVIEW_BONUS = 0
    Review.objects.create(user=user, book=BookFactory(), rating=5)
    assert not Bonus.objects.exists()


# Birthdays


@pytest.mark.parametrize("born, today, expected", [
    (date(1990, 5, 10), date(2026, 5, 10), date(2026, 5, 10)),
    (date(1990, 5, 10), date(2026, 5, 9), date(2025, 5, 10)),
    (date(1992, 2, 29), date(2026, 3, 1), date(2026, 2, 28)),
    (date(1992, 2, 29), date(2028, 2, 29), date(2028, 2, 29)),
])
def test_last_birthday(born, today, expected):
    assert bonuses.last_birthday(born, today) == expected


@pytest.mark.parametrize("days_ago, given", [(-1, False), (0, True), (29, True), (30, False)])
def test_birthday_bonus_works_for_thirty_days(days_ago, given):
    birthday = timezone.localdate() - timedelta(days=days_ago)
    user = UserFactory(birth_date=birthday.replace(year=1996))  # a leap year, so any day exists
    assert bonuses.balance(user) == (200 if given else 0)
    if given:
        expires = timezone.localtime(Bonus.objects.get().expires_at)
        assert expires.date() == birthday + timedelta(days=30) and expires.hour == 0


def test_birthday_bonus_is_given_once_with_an_email(django_capture_on_commit_callbacks):
    user = UserFactory(birth_date=timezone.localdate().replace(year=1996))
    UserFactory(birth_date=timezone.localdate().replace(year=1996), email="")
    UserFactory()
    with django_capture_on_commit_callbacks(execute=True):
        call_command("give_birthday_bonuses")
        call_command("give_birthday_bonuses")
        bonuses.balance(user)
    assert Bonus.objects.count() == 2
    assert [message.to for message in mail.outbox] == [[user.email]]
    assert "200.00 грн" in mail.outbox[0].body


def test_birth_date_is_entered_once(auth_client, user):
    url, data = reverse("accounts:profile"), {"email": user.email}
    tomorrow = timezone.localdate() + timedelta(days=1)
    assert "справжню дату" in auth_client.post(url, data | {"birth_date": tomorrow.isoformat()}).content.decode()
    auth_client.post(url, data | {"birth_date": "1990-05-10"})
    assert 'value="1990-05-10"' in auth_client.get(url).content.decode()
    auth_client.post(url, data | {"birth_date": "1990-06-10"})
    user.refresh_from_db()
    assert user.birth_date == date(1990, 5, 10)
    api = api_for(user)
    assert "birth_date" in api.patch("/api/v1/profile/", {"birth_date": "1990-06-10"}).data
    assert api.patch("/api/v1/profile/", {"birth_date": None}, format="json").status_code == 400
    assert api.patch("/api/v1/profile/", {"birth_date": "1990-05-10", "first_name": "A"}).status_code == 200


# Spending


@pytest.mark.parametrize("price, have, used", [("1000", 200, "200"), ("300", 200, "150"), ("99.99", 200, "49.99")])
def test_bonuses_pay_for_up_to_a_half(user, price, have, used):
    give(user, have)
    fill_cart(user, price)
    made = order(user, use_bonuses=True)
    assert made.bonus_used == D(used) and made.total == D(price) - D(used)
    assert bonuses.balance(user) == have - D(used)


def test_bonuses_are_not_used_without_asking(user):
    give(user)
    fill_cart(user)
    assert order(user).bonus_used == 0 and bonuses.balance(user) == 100


def test_those_that_expire_first_are_spent_first(user):
    late, soon = give(user, days=20), give(user, days=5)
    give(user, 500, days=-1)
    fill_cart(user, 300)
    order(user, use_bonuses=True)
    left = {bonus.pk: bonus.left for bonus in Bonus.objects.with_left()}
    assert (left[soon.pk], left[late.pk]) == (0, 50) and bonuses.balance(user) == 50


def test_nothing_to_spend_is_an_error(user):
    give(user, days=-1)
    give(UserFactory())
    fill_cart(user)
    with pytest.raises(CheckoutError) as error:
        order(user, use_bonuses=True)
    assert error.value.field == "use_bonuses" and not Order.objects.exists()


def test_cancelled_order_gives_bonuses_back(user):
    bonus = give(user, days=5)
    fill_cart(user)
    made = order(user, use_bonuses=True)
    assert bonuses.balance(user) == 0
    cancel_order(made)
    assert bonuses.balance(user) == 100
    assert bonuses.available(user).get().expires_at == bonus.expires_at


def test_failed_order_spends_nothing(user):
    give(user)
    book = fill_cart(user)
    type(book).objects.update(stock=0)
    with pytest.raises(OrderError):
        order(user, use_bonuses=True)
    assert bonuses.balance(user) == 100


def test_bonuses_do_not_make_delivery_dearer(first_order):
    class Method:
        @staticmethod
        def price_for(goods):
            return D("0") if goods >= 900 else D("80")

    rows = [(BookFactory(price=D("1000")), 1)]
    assert make_quote(rows, Method, first_order_percent=10, bonuses=D("200")).delivery == 0


def test_parts_of_the_rows_add_up(first_order):
    rows = [(BookFactory(price=D("33.33")), 1), (BookFactory(price=D("66.67")), 1), (BookFactory(price=D("10")), 3)]
    quote = make_quote(rows, promo=PromoCodeFactory(value=D("7")), first_order_percent=10, bonuses=D("50"))
    assert sum(quote.parts) == quote.discount
    assert quote.base_discount + quote.first_order_discount + quote.bonus_used == quote.discount
    assert quote.bonus_used == D("50.00")


def test_money_side_of_an_order_with_bonuses(user):
    """Stripe, the loyalty total and a refund all count what was really paid."""
    give(user, 200)
    fill_cart(user)
    made = order(user, use_bonuses=True)
    assert _stripe_lines(made)[0]["price_data"]["unit_amount"] == 80000
    for status in ("paid", "shipped", "delivered"):
        change_status(made, status)
    assert spent_by(user) == 800
    assert create_return(made, "damaged", {made.items.get().pk: 1}).refund == 800


# The website and the API


def test_cart_shows_and_spends_bonuses(auth_client, user, first_order):
    fill_cart(user)
    page = auth_client.get(CART).content.decode()
    assert "Знижка на перше замовлення: −100,00 грн" in page and 'name="use_bonuses"' not in page
    give(user)
    page = auth_client.get(CART).content.decode()
    assert "Використати бонуси: у вас 100,00 грн" in page
    data = {"email": user.email, "use_bonuses": "on"}
    quote = auth_client.post("/cart/checkout/", data | {"preview": "1"}).context["quote"]
    assert (quote.bonus_used, quote.total) == (100, 800) and not Order.objects.exists()
    page = auth_client.post("/cart/checkout/", data, follow=True).content.decode()
    assert "Бонуси: −100,00 грн" in page and "800,00" in page


def test_bonuses_that_have_just_expired_are_reported(auth_client, user):
    fill_cart(user)
    page = auth_client.post("/cart/checkout/", {"email": user.email, "use_bonuses": "on"}).content.decode()
    assert "Зараз у вас немає бонусів." in page and not Order.objects.exists()


def test_page_lists_every_bonus_with_its_state(auth_client, user, first_order):
    give(user)
    give(user, days=-1)
    give(user, is_revoked=True)
    give(UserFactory(), 777)
    page = auth_client.get(PAGE).content.decode()
    for text in ("100,00 / 100,00 грн", "Діє до", "Строк минув", "Забрано", "ви маєте 10% знижки", "до 50% вартості"):
        assert text in page
    assert "777" not in page
    OrderFactory(user=user)
    assert "ви маєте 10% знижки" not in auth_client.get(PAGE).content.decode()


def test_api(user, first_order):
    give(user)
    fill_cart(user)
    api = api_for(user)
    data = api.get(API).data
    assert (data["balance"], data["first_order_percent"], len(data["bonuses"])) == ("100.00", 10, 1)
    quote = api.post("/api/v1/cart/quote/", {"use_bonuses": True}).data
    assert (quote["first_order_discount"], quote["bonus_used"], quote["total"]) == ("100.00", "100.00", "800.00")
    made = api.post("/api/v1/orders/", {"email": user.email, "use_bonuses": True})
    assert made.status_code == 201 and made.data["bonus_used"] == "100.00"
    fill_cart(user)
    assert "use_bonuses" in api.post("/api/v1/orders/", {"email": user.email, "use_bonuses": True}).data
    assert APIClient().get(API).status_code == 401


def test_managers_see_bonuses_but_do_not_give_them(client, user):
    bonus, manager = give(user), StaffFactory()
    manager.groups.add(Group.objects.get(name="Order managers"))
    client.force_login(manager)
    assert user.username in client.get(reverse("admin:catalog_bonus_changelist")).content.decode()
    assert client.get(reverse("admin:catalog_bonus_change", args=[bonus.pk])).status_code == 200
    assert client.get(reverse("admin:catalog_bonus_add")).status_code == 403
