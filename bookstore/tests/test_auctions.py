"""Auctions: stages, bids, the purchase, the second bidder, e-mails, pages and the admin."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch

import pytest
import stripe
from django.contrib.auth.models import Group
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command, get_commands, load_command_class
from django.db import connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone, translation

from auctions import rules
from auctions.models import Bid, Lot
from auctions.rules import AuctionError, buy, cancel, decline, place_bid, publish, tick
from catalog.bonuses import first_order_percent
from catalog.models import Order, StockMovement
from catalog.orders import cancel_order, change_status
from catalog.pricing import CheckoutError

from .factories import AddressFactory, BookFactory, DeliveryMethodFactory, LotFactory, StaffFactory, UserFactory

pytestmark = pytest.mark.django_db
Status = Lot.Status


def move(lot, status):
    """Shift the dates into the past so that ``status`` is due, and let the clock do the rest."""
    field = {Status.TRADING: "starts_at", Status.PAYMENT: "ends_at"}[status]
    lot.refresh_from_db()
    shift = getattr(lot, field) - timezone.now() + timedelta(seconds=1)
    names = ("entries_from", "entries_until", "starts_at", "ends_at")
    Lot.objects.filter(pk=lot.pk).update(**{name: getattr(lot, name) - shift for name in names})
    tick()
    return fresh(lot)


def expire(lot):
    Lot.objects.filter(pk=lot.pk).update(pay_until=timezone.now())
    tick()
    return fresh(lot)


def fresh(lot):
    return Lot.objects.get(pk=lot.pk)


def stock(lot):
    lot.book.refresh_from_db()
    return lot.book.stock


@pytest.fixture
def lot():
    lot = LotFactory()
    publish(lot)
    return lot


@pytest.fixture
def ann():
    return UserFactory(username="ann")


@pytest.fixture
def bob():
    return UserFactory(username="bob")


@pytest.fixture
def trading(lot, ann, bob):
    """Bob leads with 1200, Ann has 1000; the step is 50."""
    place_bid(lot, ann, Decimal("1000"))
    place_bid(lot, bob, Decimal("1200"))
    return move(lot, Status.TRADING)


@pytest.fixture
def won(trading):
    """Bob has won with 1200, Ann is the second."""
    return move(trading, Status.PAYMENT)


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture
def manager():
    user = StaffFactory()
    user.groups.add(Group.objects.get(name="Order managers"))
    return user


# Terms of a lot

@pytest.mark.parametrize("kind, value, step", [
    ("percent", "5", "50.00"), ("percent", "0.01", "0.10"), ("fixed", "75.50", "75.50"),
])
def test_step(kind, value, step):
    assert LotFactory.build(book=None, step_kind=kind, step_value=Decimal(value)).step == Decimal(step)


def test_step_is_never_zero():
    assert LotFactory.build(book=None, min_bid=Decimal("0.01"), step_value=Decimal("1")).step == Decimal("0.01")


@pytest.mark.parametrize("field, value", [
    ("entries_until", -2), ("starts_at", -2), ("ends_at", -2), ("min_bid", 0), ("step_value", 0),
])
def test_wrong_terms_are_refused(field, value):
    lot = LotFactory()
    setattr(lot, field, value if field in ("min_bid", "step_value") else timezone.now() + timedelta(days=value))
    with pytest.raises(ValidationError) as error:
        lot.full_clean()
    assert field in error.value.message_dict


def test_an_auction_can_last_a_minute():
    now = timezone.now()
    minute = timedelta(minutes=1)
    LotFactory(entries_until=now + minute, starts_at=now + minute, ends_at=now + 2 * minute).full_clean()


# Publishing and the stock

def test_publishing_takes_the_copy_off_the_stock():
    lot = LotFactory()
    publish(lot)
    assert (lot.status, stock(lot)) == (Status.OPEN, 0)
    assert StockMovement.objects.get().reason == "auction"
    with pytest.raises(AuctionError):
        publish(lot)


def test_a_sold_out_book_and_a_late_lot_are_not_published():
    with pytest.raises(AuctionError):
        publish(LotFactory(book=BookFactory(stock=0)))
    late = LotFactory(entries_from=timezone.now() - timedelta(days=2))
    with pytest.raises(AuctionError):
        publish(late)
    assert (fresh(late).status, stock(late)) == (Status.DRAFT, 1)


def test_cancelling_returns_the_copy_and_tells_everyone(trading, commit, mailoutbox):
    with commit():
        cancel(trading)
    assert (fresh(trading).status, stock(trading)) == (Status.CANCELLED, 1)
    assert {letter.to[0] for letter in mailoutbox} == {"ann@example.com", "bob@example.com"}
    with pytest.raises(AuctionError):
        cancel(trading)


# Entries

def test_entry_rules(lot, ann):
    with pytest.raises(AuctionError):
        place_bid(lot, ann, Decimal("999.99"))
    with pytest.raises(AuctionError):
        place_bid(lot, UserFactory(email=""), Decimal("1000"))
    assert not lot.participants.exists()
    place_bid(lot, ann, Decimal("1000"))
    place_bid(lot, ann, Decimal("1100"))  # changes the entry
    assert [bid.amount for bid in Bid.objects.all()] == [Decimal("1100")]


@pytest.mark.parametrize("dates", [
    {"entries_from": 1, "entries_until": 2, "starts_at": 3, "ends_at": 4},
    {"entries_from": -2, "entries_until": -1, "starts_at": 3, "ends_at": 4},
])
def test_no_entries_outside_their_time(lot, ann, dates):
    Lot.objects.update(**{name: timezone.now() + timedelta(days=days) for name, days in dates.items()})
    with pytest.raises(AuctionError):
        place_bid(lot, ann, Decimal("1000"))


def test_entries_are_secret_until_the_bidding(client, lot, ann):
    place_bid(lot, ann, Decimal("1234"))
    page = client.get(lot.get_absolute_url())
    assert "1234" not in page.content.decode() and not page.context["bids"]
    move(lot, Status.TRADING)
    assert "1234" in client.get(lot.get_absolute_url()).content.decode()


# Bidding

def test_nobody_entered(lot):
    assert move(lot, Status.TRADING).status == Status.UNSOLD
    assert stock(lot) == 1


def test_the_best_entry_leads_and_the_earlier_of_equal_ones(lot, ann, bob):
    place_bid(lot, ann, Decimal("1100"))
    place_bid(lot, bob, Decimal("1100"))
    place_bid(lot, ann, Decimal("1100"))  # a repeated submit does not lose the place
    lot = move(lot, Status.TRADING)
    assert lot.top_bid.participant.user == ann and lot.next_amount == Decimal("1150")


def test_raises(trading, ann, bob):
    with pytest.raises(AuctionError):
        place_bid(trading, bob, Decimal("2000"))  # leads already
    with pytest.raises(AuctionError):
        place_bid(trading, ann, Decimal("1249.99"))
    with pytest.raises(AuctionError):
        place_bid(trading, UserFactory(), Decimal("2000"))
    place_bid(trading, ann, Decimal("1250"))
    assert fresh(trading).top_bid.participant.user == ann
    place_bid(trading, bob, Decimal("5000"))
    assert move(trading, Status.PAYMENT).offered_to.user == bob


def test_a_bid_after_the_end_is_refused_even_if_nobody_watched_the_clock(trading, ann):
    past = timezone.now() - timedelta(seconds=1)
    Lot.objects.update(ends_at=past, starts_at=past - timedelta(minutes=1), entries_until=past - timedelta(minutes=2))
    with pytest.raises(AuctionError):
        place_bid(trading, ann, Decimal("9000"))
    assert fresh(trading).status == Status.PAYMENT


def test_start_and_finish_letters(lot, ann, bob, commit, mailoutbox):
    with translation.override("en"):
        place_bid(lot, ann, Decimal("1000"))
    place_bid(lot, bob, Decimal("1200"))
    with commit():
        move(lot, Status.TRADING)
    letters = {letter.to[0]: letter for letter in mailoutbox}
    assert letters["ann@example.com"].subject.startswith("The bidding has started")
    assert letters["bob@example.com"].subject.startswith("Торги почалися")
    assert "1200,00" in letters["bob@example.com"].body and lot.get_absolute_url() in letters["bob@example.com"].body
    mailoutbox.clear()
    with commit():
        move(lot, Status.PAYMENT)
        tick()  # nothing is sent twice
    letters = {letter.to[0]: letter for letter in mailoutbox}
    assert len(mailoutbox) == 2
    assert letters["bob@example.com"].subject.startswith("Ви перемогли")
    assert "participant 2" in letters["ann@example.com"].body


def test_a_lot_missed_completely_is_finished_without_a_late_start_letter(lot, ann, commit, mailoutbox):
    place_bid(lot, ann, Decimal("1000"))
    with commit():
        assert move(lot, Status.PAYMENT).status == Status.PAYMENT
    assert [letter.subject.split(":")[0] for letter in mailoutbox] == ["Ви перемогли в аукціоні"]


# The purchase

def test_the_winner_buys_at_the_price_of_the_bid(won, bob, settings):
    settings.FIRST_ORDER_PERCENT = 10
    method = DeliveryMethodFactory(price=Decimal("80"))
    with pytest.raises(CheckoutError):
        buy(won, bob, bob.email)
    with pytest.raises(CheckoutError):
        buy(won, bob, bob.email, method)
    order = buy(won, bob, bob.email, method, AddressFactory(user=bob))
    assert (order.total, order.discount, order.delivery_address != "") == (Decimal("1280.00"), 0, True)
    assert buy(won, bob, bob.email).pk == order.pk
    assert stock(won) == 0
    change_status(order, Order.Status.PAID)
    assert (fresh(won).status, tick(), Order.objects.count()) == (Status.SOLD, 0, 1)
    assert first_order_percent(bob) == 10  # kept for the first order from the catalog


def test_only_the_present_buyer_can_buy(won, trading, ann):
    for change in (lambda: buy(won, ann, ann.email), lambda: decline(won, ann)):
        with pytest.raises(AuctionError):
            change()


def test_not_paid_in_time_goes_to_the_second_and_then_nobody(won, ann, bob, commit, mailoutbox):
    with commit():
        lot = expire(won)
    assert (lot.status, lot.offered_to.user, stock(lot)) == (Status.PAYMENT, ann, 0)
    assert lot.pay_until > timezone.now() + timedelta(hours=23)
    assert {(letter.to[0], letter.subject.split(":")[0]) for letter in mailoutbox} == {
        ("bob@example.com", "Час на купівлю минув"), ("ann@example.com", "Ви можете купити книгу"),
    }
    assert "1000,00" in next(letter.body for letter in mailoutbox if letter.to == ["ann@example.com"])
    with pytest.raises(AuctionError):
        buy(lot, bob, bob.email)
    lot = expire(lot)
    assert (lot.status, lot.offered_to, stock(lot)) == (Status.UNSOLD, None, 1)


def test_the_third_is_not_asked(lot, ann, bob):
    for user, amount in ((ann, 1000), (bob, 1200), (UserFactory(), 1100)):
        place_bid(lot, user, Decimal(amount))
    lot = expire(move(lot, Status.PAYMENT))
    assert lot.offered_to.number == 3
    assert expire(lot).status == Status.UNSOLD


def test_an_unpaid_order_is_cancelled_and_the_second_buys(won, ann, bob):
    order = buy(won, bob, bob.email)
    lot = expire(won)
    order.refresh_from_db()
    assert (order.status, lot.offered_to.user, stock(lot)) == (Order.Status.CANCELLED, ann, 0)
    second = buy(lot, ann, ann.email)
    change_status(second, Order.Status.PAID)
    assert (second.total, fresh(lot).status, stock(lot)) == (Decimal("1000.00"), Status.SOLD, 0)


def test_giving_up(won, ann, bob):
    decline(won, bob)
    assert fresh(won).offered_to.user == ann
    order = buy(won, ann, ann.email)
    with pytest.raises(AuctionError):
        decline(won, ann)
    with pytest.raises(AuctionError):
        cancel(fresh(won))
    cancel_order(order, ann)
    assert (fresh(won).status, stock(won)) == (Status.UNSOLD, 1)


def test_a_paid_order_cancelled_by_the_shop_returns_the_book_to_the_catalog(won, bob):
    order = buy(won, bob, bob.email)
    change_status(order, Order.Status.PAID)
    cancel_order(order, allow_paid=True)
    assert (fresh(won).status, stock(won)) == (Status.CANCELLED, 1)


def test_a_payment_in_progress_is_waited_for(won, bob, stripe_settings):
    order = buy(won, bob, bob.email)
    Order.objects.filter(pk=order.pk).update(stripe_session_id="cs_1")
    with patch.object(stripe.checkout.Session, "retrieve") as retrieve:
        retrieve.return_value.status = "complete"
        lot = expire(won)
        assert tick() == 0  # Stripe is not asked every few seconds
    assert retrieve.call_count == 1
    assert (lot.status, lot.offered_to.user) == (Status.PAYMENT, bob) and lot.pay_until > timezone.now()


def test_abandoned_orders_of_auctions_have_their_own_time(won, bob):
    buy(won, bob, bob.email)
    Order.objects.update(created_at=timezone.now() - timedelta(days=9))
    call_command("cancel_expired_orders")
    assert Order.objects.get().status == Order.Status.NEW


def test_one_broken_lot_does_not_stop_the_others(lot):
    other = LotFactory()
    publish(other)
    Lot.objects.update(
        entries_from=timezone.now() - timedelta(days=3), entries_until=timezone.now() - timedelta(days=2),
        starts_at=timezone.now() - timedelta(days=1),
    )
    real = rules._start

    def start(current):
        if current.pk == lot.pk:
            raise RuntimeError
        real(current)

    with patch.object(rules, "_start", start):
        assert tick() == 1
    assert (fresh(lot).status, fresh(other).status) == (Status.OPEN, Status.UNSOLD)


def test_command(lot, capsys):
    call_command("run_auctions", once=True)
    assert "Lots moved: 0." in capsys.readouterr().out
    with patch("auctions.worker.time.sleep", side_effect=KeyboardInterrupt):
        call_command("run_auctions")
    assert "Stopped." in capsys.readouterr().out


# Pages

def test_lists(client, lot):
    LotFactory()
    url = reverse("auctions:lot_list")
    assert [item.pk for item in client.get(url).context["lots"]] == [lot.pk]
    assert not client.get(url, {"state": "past"}).context["lots"]
    cancel(lot)
    assert [item.pk for item in client.get(url, {"state": "past"}).context["lots"]] == [lot.pk]


def test_draft_is_seen_only_by_the_staff(client, manager):
    url = LotFactory().get_absolute_url()
    assert client.get(url).status_code == 404
    client.force_login(manager)
    assert "ще не бачать" in client.get(url).content.decode()


def test_the_whole_way_on_the_website(lot, ann, bob):
    guest, first, second = Client(), Client(), Client()
    first.force_login(ann)
    second.force_login(bob)
    page, bid = lot.get_absolute_url(), reverse("auctions:lot_bid", args=[lot.pk])
    assert "Увійдіть, щоб узяти участь" in guest.get(page).content.decode()
    assert guest.post(bid, {"amount": "1000"}).url.startswith(reverse("accounts:login"))
    assert "початкову ставку прийнято" in first.post(bid, {"amount": "1000"}, follow=True).content.decode()
    assert "не меншою" in second.post(bid, {"amount": "1"}, follow=True).content.decode()
    assert "Введіть суму" in second.post(bid, {"amount": "x"}, follow=True).content.decode()
    second.post(bid, {"amount": "1200"})
    move(lot, Status.TRADING)
    assert "Вашу ставку перебито" in first.get(page).content.decode()
    html = second.get(page).content.decode()
    assert "Ви лідируєте" in html and 'id="bid-form"' not in html
    assert "bob" not in guest.get(page).content.decode()  # only numbers
    assert "Зараз вона найвища" in first.post(bid, {"amount": "1250"}, follow=True).content.decode()
    move(lot, Status.PAYMENT)
    buy_url = reverse("auctions:lot_buy", args=[lot.pk])
    assert "Ви перемогли" in first.get(page).content.decode()
    assert "не пропонується" in second.post(buy_url, {"email": "b@example.com"}, follow=True).content.decode()
    DeliveryMethodFactory()
    refused = first.post(buy_url, {"email": "a@example.com"})
    assert refused.status_code == 200 and refused.context["form"].errors["delivery_method"]
    assert first.post(buy_url, {"email": "wrong"}).context["form"].errors["email"]
    order_page = first.post(buy_url, {
        "email": "a@example.com", "delivery_method": DeliveryMethodFactory(needs_address=False).pk,
    }, follow=True)
    assert order_page.context["order"].goods_total == Decimal("1250")
    assert "Перейти до замовлення" in first.get(page).content.decode()


def test_decline_on_the_website(won, bob, client):
    client.force_login(bob)
    url = reverse("auctions:lot_decline", args=[won.pk])
    assert "відмовилися" in client.post(url, follow=True).content.decode()
    assert "не пропонується" in client.post(url, follow=True).content.decode()


def test_live_part_changes_its_version_only_with_the_auction(trading, client, ann):
    def poll():
        response = client.get(trading.get_absolute_url(), headers={"x-live-poll": "1"})
        assert b"<html" not in response.content and "no-store" in response["Cache-Control"]
        return response.context["version"]

    before = poll()
    assert poll() == before
    place_bid(trading, ann, Decimal("1300"))
    assert poll() != before


def test_my_auctions(auth_client, client, won, bob, ann):
    url = reverse("accounts:auctions")
    assert "ще не брали участі" in auth_client.get(url).content.decode()
    client.force_login(bob)
    assert "Книга пропонується вам" in client.get(url).content.decode()
    client.force_login(ann)
    assert "Книга пропонується вам" not in client.get(url).content.decode()


def test_book_page_leads_to_the_auction_and_the_book_cannot_be_deleted(client, lot, editor):
    page = reverse("catalog:book_detail", args=[lot.book_id])
    assert lot.get_absolute_url() in client.get(page).content.decode()
    client.force_login(editor)
    response = client.post(reverse("catalog:book_delete", args=[lot.book_id]), follow=True)
    assert "видалити не можна" in response.content.decode()


# Planning on the website

def plan_data(book, **changes):
    return {
        "book": book.pk, "min_bid": "1000", "step_kind": "percent", "step_value": "5",
        "entries_length_0": "2", "entries_length_1": "1", "bidding_length_0": "3", "bidding_length_1": "60",
        "pause_0": "0", "pause_1": "1", "entries_from": "",
        **changes,
    }


def test_plan_and_publish(client, manager):
    client.force_login(manager)
    book, add, plan = BookFactory(stock=1), reverse("auctions:lot_create"), reverse("auctions:lot_plan")
    assert "Аукціонів ще немає" in client.get(plan).content.decode()
    assert client.get(add, {"book": book.pk}).context["form"]["book"].value() == str(book.pk)
    assert client.get(add, {"book": "x", "copy": "x"}).status_code == 200
    for name in ("entries_length_0", "bidding_length_0"):
        for value in ("", "0", "-1", "x"):
            errors = client.post(add, plan_data(book, **{name: value})).context["form"].errors
            assert list(errors) == [name[:-2]]
    far = client.post(add, plan_data(book, entries_from="9999-12-31T23:59", bidding_length_1="1440"))
    assert "entries_from" in far.context["form"].errors
    assert not Lot.objects.exists()
    client.post(add, plan_data(book))
    draft = Lot.objects.get()
    assert (draft.status, stock(draft)) == (Status.DRAFT, 1)
    edit = reverse("auctions:lot_update", args=[draft.pk])
    html = client.get(edit).content.decode()
    assert 'name="bidding_length_0" value="3"' in html and '<option value="60" selected>' in html
    response = client.post(edit, plan_data(book, min_bid="1500", pause_0="", publish="1"))
    lot = fresh(draft)
    assert (response.url, lot.status, lot.min_bid, stock(lot)) == (lot.get_absolute_url(), Status.OPEN, 1500, 0)
    assert abs(lot.entries_from - timezone.now()) < timedelta(minutes=1)
    assert lot.starts_at == lot.entries_until == lot.entries_from + timedelta(minutes=2)
    assert lot.ends_at - lot.starts_at == timedelta(hours=3)
    assert set(client.get(edit).context["form"].fields) == {"text", "text_en"}
    client.post(edit, {"text": "Підпис автора", "min_bid": "1"})
    assert (fresh(lot).text, fresh(lot).min_bid) == ("Підпис автора", 1500)
    client.post(reverse("auctions:lot_cancel", args=[lot.pk]))
    assert (fresh(lot).status, stock(lot)) == (Status.CANCELLED, 1)
    copy = client.get(add, {"copy": lot.pk}).context["form"].initial
    assert (copy["book"], copy["bidding_length"]) == (book, timedelta(hours=3)) and "entries_from" not in copy
    assert "Скасовано" in client.get(plan).content.decode()


def test_plan_for_later(client, manager):
    client.force_login(manager)
    begin = timezone.localtime().replace(second=0, microsecond=0) + timedelta(days=2)
    data = plan_data(BookFactory(), entries_from=begin.strftime("%Y-%m-%dT%H:%M"), pause_0="1", pause_1="1440")
    client.post(reverse("auctions:lot_create"), data)
    lot = Lot.objects.get()
    assert (lot.entries_from, lot.starts_at - lot.entries_until) == (begin, timedelta(days=1))
    form = client.get(reverse("auctions:lot_update", args=[lot.pk])).context["form"]
    assert begin.strftime("%Y-%m-%dT%H:%M") in str(form["entries_from"])
    client.post(reverse("auctions:lot_publish", args=[lot.pk]))
    assert (fresh(lot).status, fresh(lot).entries_from) == (Status.OPEN, begin)
    assert "Ставки ще не приймаються" in client.get(lot.get_absolute_url()).content.decode()


def test_a_late_beginning(client, manager):
    client.force_login(manager)
    data = plan_data(BookFactory(), entries_from="2020-01-01T10:00")
    response = client.post(reverse("auctions:lot_create"), data | {"publish": "1"}, follow=True)
    assert "Час подання початкових ставок уже минув" in response.content.decode()
    lot = Lot.objects.get()
    assert lot.status == Status.DRAFT
    # A draft from the list begins now and keeps its lengths.
    client.post(reverse("auctions:lot_publish", args=[lot.pk]))
    lot = fresh(lot)
    assert lot.status == Status.OPEN and abs(lot.entries_from - timezone.now()) < timedelta(minutes=1)
    assert (lot.entries_until - lot.entries_from, lot.ends_at - lot.starts_at) == (
        timedelta(minutes=2), timedelta(hours=3),
    )


def test_a_draft_that_cannot_be_published_opens_for_editing(client, manager):
    client.force_login(manager)
    book = BookFactory(stock=1)
    client.post(reverse("auctions:lot_create"), plan_data(book))
    lot = Lot.objects.get()
    type(book).objects.update(stock=0)
    response = client.post(reverse("auctions:lot_publish", args=[lot.pk]))
    assert response.url == reverse("auctions:lot_update", args=[lot.pk])
    assert fresh(lot).status == Status.DRAFT


def test_ready_bids(lot, ann, bob, client):
    client.force_login(ann)
    page = client.get(lot.get_absolute_url())
    assert page.context["quick_amounts"] == [1000, 1050, 1200]
    assert [state for _title, _dates, state in page.context["steps"]] == ["now", "next", "next"]
    assert 'name="amount" value="1050"' in page.content.decode().replace(".00", "")
    client.post(reverse("auctions:lot_bid", args=[lot.pk]), {"amount": "1050"})
    place_bid(lot, bob, Decimal("1100"))
    move(lot, Status.TRADING)
    page = client.get(lot.get_absolute_url())
    assert page.context["quick_amounts"] == [1150, 1200, 1350]
    assert [state for _title, _dates, state in page.context["steps"]] == ["done", "now", "next"]
    assert "Мої ставки" in client.get(reverse("auctions:my_bids")).content.decode()


def test_planning_is_only_for_the_staff(auth_client, client, lot):
    edit = reverse("auctions:lot_update", args=[lot.pk])
    pages = [reverse("auctions:lot_plan"), reverse("auctions:lot_create"), edit]
    for page in pages:
        assert auth_client.get(page).status_code == 403
        assert client.get(page).status_code == 302
    for name in ("lot_publish", "lot_cancel"):
        assert auth_client.post(reverse(f"auctions:{name}", args=[lot.pk])).status_code == 403
    assert reverse("auctions:lot_plan") not in auth_client.get(reverse("auctions:lot_list")).content.decode()


def test_development_server_keeps_the_time():
    command = load_command_class(get_commands()["runserver"], "runserver")
    with (
        patch("auctions.management.commands.runserver.watch") as watch,
        patch("django.contrib.staticfiles.management.commands.runserver.Command.inner_run") as serve,
    ):
        command.inner_run()
    assert watch.called and serve.called


# Admin and demo data

def test_admin(client, manager, won, ann):
    client.force_login(manager)
    url = reverse("admin:auctions_lot_changelist")
    draft = LotFactory()
    client.post(url, {"action": "publish_lots", "_selected_action": [draft.pk, won.pk]})
    assert (fresh(draft).status, fresh(won).status) == (Status.OPEN, Status.PAYMENT)
    client.post(url, {"action": "cancel_lots", "_selected_action": [draft.pk]})
    assert fresh(draft).status == Status.CANCELLED
    selected = [won.pk, LotFactory().pk]
    client.post(url, {"action": "delete_selected", "_selected_action": selected, "post": "yes"})
    assert Lot.objects.filter(pk__in=selected).count() == 2  # one of them is not a draft
    client.post(url, {"action": "delete_selected", "_selected_action": selected[1:], "post": "yes"})
    assert not Lot.objects.filter(pk=selected[1]).exists()
    change = reverse("admin:auctions_lot_change", args=[won.pk])
    fields = client.get(change).context["adminform"].form.fields
    assert set(fields) == {"text", "text_en"}
    assert client.get(reverse("admin:auctions_lot_delete", args=[won.pk])).status_code == 403
    assert client.get(reverse("admin:auctions_lot_delete", args=[LotFactory().pk])).status_code == 200
    assert client.get(reverse("admin:auctions_lot_add")).status_code == 200
    assert "ann" in client.get(reverse("admin:auctions_bid_changelist")).content.decode()


def test_admin_creates_a_draft_and_checks_the_dates(client, manager):
    client.force_login(manager)
    book, url = BookFactory(), reverse("admin:auctions_lot_add")
    data = {
        "book": book.pk, "min_bid": "1000", "step_kind": "fixed", "step_value": "10",
        "participants-TOTAL_FORMS": 0, "participants-INITIAL_FORMS": 0,
    }
    for name, day in (("entries_from", 1), ("entries_until", 2), ("starts_at", 2), ("ends_at", 1)):
        data |= {f"{name}_0": f"2030-01-0{day}", f"{name}_1": "10:00:00"}
    assert client.post(url, data).context["adminform"].form.errors["ends_at"]
    assert client.post(url, data | {"ends_at_0": "2030-01-03"}).status_code == 302
    assert Lot.objects.get().status == Status.DRAFT


def test_demo_lots():
    call_command("seed_demo")
    call_command("seed_demo")
    assert [lot.status for lot in Lot.objects.all()] == [Status.OPEN, Status.OPEN]


# Parallel actions

@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
@pytest.mark.django_db(transaction=True)
def test_parallel_equal_raises_are_accepted_once():
    lot, users = LotFactory(), UserFactory.create_batch(6)
    publish(lot)
    for user in users:
        place_bid(lot, user, Decimal("1000"))
    move(lot, Status.TRADING)
    barrier = Barrier(5)

    def bid(user):
        try:
            barrier.wait(timeout=10)
            place_bid(lot, user, Decimal("1050"))
            return True
        except AuctionError:
            return False
        finally:
            connection.close()

    with ThreadPoolExecutor(5) as pool:
        assert sum(pool.map(bid, users[1:])) == 1


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
@pytest.mark.django_db(transaction=True)
def test_parallel_entries_get_different_numbers_and_the_lot_finishes_once():
    lot, users, barrier = LotFactory(), UserFactory.create_batch(5), Barrier(5)
    publish(lot)

    def run(action):
        try:
            barrier.wait(timeout=10)
            action()
        finally:
            connection.close()

    with ThreadPoolExecutor(5) as pool:
        list(pool.map(run, [lambda user=user: place_bid(lot, user, Decimal("1000")) for user in users]))
    assert sorted(lot.participants.values_list("number", flat=True)) == [1, 2, 3, 4, 5]
    move(lot, Status.TRADING)
    mail.outbox.clear()
    past = timezone.now() - timedelta(seconds=1)
    Lot.objects.update(ends_at=past, starts_at=past - timedelta(minutes=1), entries_until=past - timedelta(minutes=2))
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(run, [tick] * 5))
    assert fresh(lot).status == Status.PAYMENT
    assert len(mail.outbox) == 5  # one letter to each participant
