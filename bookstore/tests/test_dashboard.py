"""The dashboard of the owner: numbers, filters, stock advice and demo sales."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.core.management import CommandError, call_command
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from catalog.dashboard import dashboard
from catalog.models import Book, Order, ReturnItem, ReturnRequest
from catalog.reports import sales_report

from .factories import (
    AuthorFactory, BookFactory, CategoryFactory, EbookFactory, OrderFactory, OrderItemFactory, PaidOrderFactory,
    PublisherFactory, StaffFactory, UserFactory,
)

pytestmark = pytest.mark.django_db
D = Decimal
URL = "/reports/dashboard/"
MARCH = (date(2026, 3, 1), date(2026, 3, 10))


def sell(day, *lines, **fields):
    """``lines`` are (book, copies, price) or (book, copies, price, more fields of the row)."""
    order = PaidOrderFactory(paid_at=timezone.make_aware(datetime.fromisoformat(day)), **fields)
    for book, quantity, price, *more in lines:
        OrderItemFactory(order=order, book=book, quantity=quantity, unit_price=D(price), **(more[0] if more else {}))
    return order


@pytest.fixture
def manager(client):
    user = StaffFactory()
    user.groups.add(Group.objects.get(name="Order managers"))
    client.force_login(user)
    return user


@pytest.fixture
def novel():
    return BookFactory(title="Novel", category=CategoryFactory(name="Prose", slug="prose"), author="Ann", stock=3)


@pytest.fixture
def manual():
    return EbookFactory(
        title="Manual", category=CategoryFactory(name="IT", slug="it"), author="Bob", stock=500,
        publisher=PublisherFactory(),
    )


@pytest.fixture
def sales(novel, manual):
    sell("2026-03-01 00:00", (novel, 2, "100", {"discount": D("20")}), (manual, 1, "50"),
         discount=D("20"), delivery_price=D("80"))
    sell("2026-03-10 23:59", (manual, 1, "30", {"electronic": True}))
    sell("2026-02-28 23:59", (novel, 1, "100"))
    sell("2026-03-11 00:00", (novel, 9, "100"))
    sell("2026-03-05 12:00", (novel, 9, "100"), status=Order.Status.CANCELLED)
    OrderItemFactory(order=OrderFactory(), book=novel)


def numbers(rows):
    return [(row["name"], row["copies"], row["money"]) for row in rows]


def test_totals_leave_out_delivery_cancelled_and_unpaid_orders(sales):
    data = dashboard(*MARCH)
    assert data["totals"] == {"copies": 4, "money": D("260.00"), "orders": 2, "average": D("130.00")}
    report = sales_report(*MARCH)
    assert data["totals"]["money"] == report["goods"] - report["discount"]
    # The previous ten days had one order with one copy for 100.
    assert [tile["change"] for tile in data["tiles"]] == [300, 160, 100, 30]
    assert (data["previous_from"], data["previous_to"]) == (date(2026, 2, 19), date(2026, 2, 28))


def test_every_chart_splits_the_same_sales(sales):
    data = dashboard(*MARCH, measure="money")
    split = [("Novel", 2, D("180.00")), ("Manual", 2, D("80.00"))]
    assert numbers(data["books"]) == split
    assert [row[1:] for row in numbers(data["categories"])] == [row[1:] for row in split]
    assert [row["name"] for row in data["authors"]] == ["Ann", "Bob"]
    assert [bar["money"] for bar in data["timeline"]["bars"]] == [D("230"), *[0] * 8, D("30")]
    assert [part["value"] for part in data["formats"]["parts"]] == [D("230"), D("30")]
    assert (data["books"][0]["width"], data["books"][1]["width"]) == ("100.00", "44.44")


def test_discount_of_an_old_order_is_shared_in_proportion(novel, manual):
    sell("2026-03-01 10:00", (novel, 1, "300"), (manual, 1, "100"), discount=D("40"))
    data = dashboard(*MARCH, measure="money")
    assert numbers(data["books"]) == [("Novel", 1, D("270.00")), ("Manual", 1, D("90.00"))]


@pytest.mark.parametrize("filters, copies, money", [
    ({"category": "prose"}, 2, "180"), ({"category": "it"}, 2, "80"), ({"edition": "paper"}, 3, "230"),
    ({"edition": "ebook"}, 1, "30"), ({"category": "prose", "edition": "ebook"}, 0, "0"),
])
def test_filters(client, manager, sales, filters, copies, money):
    page = client.get(URL, {"date_from": "2026-03-01", "date_to": "2026-03-10"} | filters)
    totals = page.context["data"]["totals"]
    assert (page.status_code, totals["copies"], totals["money"]) == (200, copies, D(money))


def test_publisher_filter(client, manager, sales, manual):
    page = client.get(URL, {"date_from": "2026-03-01", "date_to": "2026-03-10", "publisher": manual.publisher_id})
    assert numbers(page.context["data"]["books"]) == [("Manual", 2, D("80.00"))]


def test_links_keep_the_other_filters(client, manager, sales):
    page = client.get(URL, {"date_from": "2026-03-01", "date_to": "2026-03-10", "edition": "paper", "measure": "money"})
    link = page.context["data"]["categories"][0]["link"]
    assert link == "?date_from=2026-03-01&date_to=2026-03-10&edition=paper&measure=money&category=prose"
    assert client.get(URL + link).context["data"]["totals"]["copies"] == 2
    assert all("edition=paper" in item["link"] for item in page.context["presets"])


def test_book_with_two_authors_and_a_deleted_book(novel):
    novel.authors.add(AuthorFactory(name="Zoe"))
    gone = BookFactory(title="Gone")
    sell("2026-03-02 10:00", (novel, 1, "10"), (gone, 1, "5"))
    gone.delete()
    data = dashboard(*MARCH, measure="money")
    assert [row["name"] for row in data["authors"]] == ["Ann", "Zoe"]
    assert numbers(data["books"]) == [("Novel", 1, D("10.00")), ("Gone", 1, D("5.00"))]
    assert data["categories"][1]["object"] is None
    assert data["totals"]["copies"] == 2


@pytest.mark.parametrize("last, bars", [
    (date(2026, 1, 31), 31), (date(2026, 2, 1), 5), (date(2026, 12, 31), 12), (date(2029, 12, 31), 4),
])
def test_length_of_the_period_chooses_the_bars(novel, last, bars):
    sell("2026-01-01 10:00", (novel, 1, "10"))
    timeline = dashboard(date(2026, 1, 1), last)["timeline"]["bars"]
    assert (len(timeline), sum(bar["copies"] for bar in timeline)) == (bars, 1)


def test_weekdays_show_an_average_day(novel):
    sell("2026-03-02 10:00", (novel, 3, "10"))  # Monday
    bars = dashboard(date(2026, 3, 2), date(2026, 3, 15))["weekdays"]["bars"]
    assert [bar["copies"] for bar in bars] == [D("1.5"), *[0] * 6]


def test_new_and_returning_buyers(novel):
    regular = UserFactory()
    sell("2026-01-01 10:00", (novel, 1, "10"), user=regular)
    sell("2026-03-02 10:00", (novel, 1, "10"), user=regular)
    sell("2026-03-02 10:00", (novel, 1, "10"))
    twice = UserFactory()
    sell("2026-03-02 10:00", (novel, 1, "10"), user=twice)
    sell("2026-03-03 10:00", (novel, 1, "10"), user=twice)
    assert [part["value"] for part in dashboard(*MARCH)["buyers"]["parts"]] == [2, 1]


def test_stock_advice(sales, novel, manual):
    idle = BookFactory(title="Idle", stock=2, price=D("70"))
    BookFactory(title="Sold out long ago", stock=0)
    stock = dashboard(*MARCH)["stock"]
    # Two copies in ten days, three are left.
    assert [(row["book"], row["sold"], row["days"]) for row in stock["ending"]] == [(novel, 2, 15)]
    assert list(stock["idle"]) == [idle]
    assert stock["idle_total"] == {"count": 1, "money": D("140")}
    assert dashboard(*MARCH, category=manual.category)["stock"]["ending"] == []
    assert dashboard(*MARCH, edition="ebook")["stock"] is None


def test_returned_copies(sales, novel, manual):
    order = Order.objects.get(discount=D("20"))
    request = ReturnRequest.objects.create(
        order=order, status=ReturnRequest.Status.RECEIVED, reason="damaged", refund=D("90"),
        received_at=timezone.make_aware(datetime(2026, 3, 4)),
    )
    ReturnItem.objects.create(request=request, order_item=order.items.get(book=novel), quantity=1)
    assert dashboard(*MARCH)["returned"] == 1
    assert dashboard(*MARCH, category=manual.category)["returned"] == 0


@pytest.mark.parametrize("query", [
    {"date_from": "2026-03-02", "date_to": "2026-03-01"}, {"date_from": "0001-01-01", "date_to": "0001-01-02"},
    {"date_from": "2001-01-01", "date_to": "2026-01-01"}, {"category": "nothing"}, {"edition": "stone"},
    {"publisher": "x"}, {"measure": "x"},
])
def test_wrong_filters(client, manager, query):
    assert client.get(URL, query).status_code == 400


def test_page_is_only_for_those_who_see_the_report(client, admin_user):
    assert client.get(URL).status_code == 302
    client.force_login(UserFactory())
    assert client.get(URL).status_code == 403
    client.force_login(admin_user)
    page = client.get(URL)
    assert "продажів не було" in page.content.decode()
    assert f'href="{URL}"' in client.get("/").content.decode()


def test_sizes_of_bars_are_valid_css_in_ukrainian(client, manager, sales):
    html = client.get(URL, {"date_from": "2026-03-01", "date_to": "2026-03-10", "measure": "money"}).content.decode()
    assert "width: 44.44%" in html and "44,44%" not in html


def test_english_page(client, manager):
    novel = BookFactory(title="Кобзар", title_en="Kobzar")
    sell(timezone.localtime().strftime("%Y-%m-%d %H:%M"), (novel, 1, "10"))
    html = client.get(URL, headers={"accept-language": "en"}).content.decode()
    assert "Best-selling books" in html and "Kobzar" in html and "Кобзар" not in html


def test_demo_sales_are_added_once_and_deleted_without_a_trace(client, manager):
    with pytest.raises(CommandError):
        call_command("seed_sales", verbosity=0)
    BookFactory.create_batch(5, stock=7)
    EbookFactory()
    real = OrderItemFactory(order=PaidOrderFactory()).order
    before = User.objects.count(), Book.objects.count()
    call_command("seed_sales", days=60, verbosity=0)
    today = timezone.localdate()
    page = client.get(URL, {"date_from": today - timedelta(days=59), "date_to": today})
    assert page.context["data"]["totals"]["orders"] > 50
    assert Book.objects.filter(stock=7).count() == 5
    with pytest.raises(CommandError):
        call_command("seed_sales", verbosity=0)
    call_command("seed_sales", delete=True, verbosity=0)
    assert list(Order.objects.all()) == [real]
    assert (User.objects.count(), Book.objects.count()) == before


def test_url_name():
    assert reverse("catalog:dashboard") == URL
