"""Auctions in the REST API: access, secrecy of the entries, bids, the purchase and managing the lots."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from auctions.models import Lot
from auctions.rules import place_bid, publish

from .factories import AddressFactory, BookFactory, DeliveryMethodFactory, LotFactory, StaffFactory, UserFactory
from .test_auctions import Status, move, stock

pytestmark = pytest.mark.django_db
API = "/api/v1/auctions/"


def api_for(user=None):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def lot():
    lot = LotFactory()
    publish(lot)
    return lot


@pytest.fixture
def manager():
    user = StaffFactory()
    user.groups.add(Group.objects.get(name="Order managers"))
    return api_for(user)


def test_reading_and_secret_entries(lot, user):
    LotFactory()
    place_bid(lot, user, Decimal("1500"))
    assert [row["id"] for row in api_for().get(API).data["results"]] == [lot.pk]
    data = api_for().get(f"{API}{lot.pk}/").data
    assert (data["participants"], data["current_price"], data["leader"], data["bids"], data["my_entry"]) == (
        1, None, None, [], None,
    )
    assert (data["step"], data["next_amount"]) == ("50.00", "1000.00")
    mine = api_for(user).get(f"{API}{lot.pk}/").data["my_entry"]
    assert (mine["best_amount"], mine["leading"]) == ("1500.00", False)
    move(lot, Status.TRADING)
    data = api_for(user).get(f"{API}{lot.pk}/").data
    assert (data["current_price"], data["next_amount"], data["leader"]) == ("1500.00", "1550.00", 1)
    assert data["my_entry"]["leading"] and data["bids"][0]["participant"] == 1


def test_filters(lot, user):
    place_bid(lot, user, Decimal("1000"))
    other = LotFactory()
    publish(other)
    Lot.objects.filter(pk=other.pk).update(status=Status.SOLD)

    def ids(client, **params):
        return [row["id"] for row in client.get(API, params).data["results"]]

    assert ids(api_for(), running="true") == [lot.pk] and ids(api_for(), running="false") == [other.pk]
    assert ids(api_for(user), mine="true") == [lot.pk] and ids(api_for(user), mine="false") == [other.pk]
    assert ids(api_for(), mine="true") == []


def test_the_whole_way(lot, user):
    rival, me, url = api_for(UserFactory()), api_for(user), f"{API}{lot.pk}/"
    assert api_for().post(f"{url}bid/", {"amount": "1000"}).status_code == 401
    assert me.post(f"{url}bid/", {"amount": "1"}).status_code == 409
    assert me.post(f"{url}bid/", {"amount": "x"}).status_code == 400
    assert me.post(f"{url}bid/", {"amount": "1000"}).status_code == 200
    rival.post(f"{url}bid/", {"amount": "1000"})
    move(lot, Status.TRADING)
    assert rival.post(f"{url}bid/", {"amount": "1050"}).data["leader"] == 2
    assert me.post(f"{url}bid/", {"amount": "1100"}).data["current_price"] == "1100.00"
    move(lot, Status.PAYMENT)
    assert me.get(url).data["my_entry"]["can_buy"] is True
    method, foreign = DeliveryMethodFactory(), AddressFactory()
    assert rival.post(f"{url}buy/", {}).status_code == 409
    assert "delivery_method" in me.post(f"{url}buy/", {}).data
    assert me.post(f"{url}buy/", {"delivery_method": method.pk, "address": foreign.pk}).status_code == 400
    response = me.post(f"{url}buy/", {"delivery_method": method.pk, "address": AddressFactory(user=user).pk})
    assert response.status_code == 201 and response.data["total"] == "1180.00"
    assert me.delete(f"/api/v1/orders/{response.data['id']}/").status_code == 409
    assert me.post(f"{url}decline/").status_code == 409
    assert me.post(f"/api/v1/orders/{response.data['id']}/cancel/").status_code == 200
    assert rival.post(f"{url}decline/").data["status"] == "unsold"
    assert stock(lot) == 1


def test_buying_without_any_email(lot, user):
    place_bid(lot, user, Decimal("1000"))
    move(lot, Status.PAYMENT)
    user.email = ""
    user.save()
    assert "email" in api_for(user).post(f"{API}{lot.pk}/buy/", {}).data


def test_managing(manager, user):
    now = timezone.now()
    data = {
        "book_id": BookFactory(stock=1).pk, "min_bid": "500", "step_kind": "fixed", "step_value": "25",
        "entries_until": now + timedelta(hours=1), "starts_at": now + timedelta(hours=1),
        "ends_at": now + timedelta(hours=2),
    }
    assert api_for(user).post(API, data).status_code == 403
    assert "ends_at" in manager.post(API, data | {"ends_at": now}).data
    created = manager.post(API, data)
    assert created.status_code == 201 and created.data["status"] == "draft", created.data
    url = f"{API}{created.data['id']}/"
    assert api_for(user).get(url).status_code == 404
    assert manager.patch(url, {"min_bid": "600"}).data["min_bid"] == "600.00"
    assert api_for(user).post(f"{url}publish/").status_code == 403
    assert manager.post(f"{url}publish/").data["status"] == "open"
    assert manager.patch(url, {"min_bid": "700"}).status_code == 409
    assert manager.patch(url, {"text": "Перше видання"}).data["text"] == "Перше видання"
    assert manager.delete(url).status_code == 409
    assert manager.post(f"{url}cancel/").data["status"] == "cancelled"
    assert manager.post(f"{url}publish/").status_code == 409
    assert manager.delete(f"{API}{LotFactory().pk}/").status_code == 204


def test_a_book_with_a_lot_cannot_be_deleted(lot, editor):
    assert api_for(editor).delete(f"/api/v1/books/{lot.book_id}/").status_code == 409
