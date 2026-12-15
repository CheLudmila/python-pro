"""Async views run through ``AsyncClient`` and hit the DB with the async ORM."""

import inspect
import json

import pytest
from asgiref.sync import sync_to_async
from django.urls import reverse

from catalog import async_views

from .factories import BookFactory, CategoryFactory, OrderFactory, OrderItemFactory

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


@pytest.mark.parametrize("view", [
    async_views.book_search_api, async_views.book_detail_api,
    async_views.catalog_stats_api, async_views.my_orders_api,
])
async def test_views_are_coroutine_functions(view):
    assert inspect.iscoroutinefunction(view)


async def test_search_api_returns_matching_books(async_client):
    await sync_to_async(BookFactory)(title="Async Python", author="Guido", price="10.00")
    await sync_to_async(BookFactory)(title="Cooking", author="Chef")
    response = await async_client.get(reverse("catalog:api_book_search"), {"q": "python"})
    assert response.status_code == 200
    data = json.loads(response.content)
    assert data["count"] == 1
    assert data["results"][0]["title"] == "Async Python"
    assert data["results"][0]["price"] == "10.00"


async def test_search_api_without_query_lists_books_and_filters_stock(async_client):
    await sync_to_async(BookFactory)(title="Available", stock=2)
    await sync_to_async(BookFactory)(title="Gone", stock=0)
    everything = json.loads((await async_client.get(reverse("catalog:api_book_search"))).content)
    in_stock = json.loads((await async_client.get(reverse("catalog:api_book_search"), {"in_stock": "1"})).content)
    assert everything["count"] == 2
    assert [b["title"] for b in in_stock["results"]] == ["Available"]


async def test_book_detail_api(async_client):
    book = await sync_to_async(BookFactory)(title="Detail", stock=3)
    response = await async_client.get(reverse("catalog:api_book_detail", args=[book.pk]))
    payload = json.loads(response.content)
    assert payload["id"] == book.pk and payload["stock"] == 3
    assert payload["category"] == (await sync_to_async(lambda: book.category.name)())


async def test_book_detail_api_404(async_client):
    response = await async_client.get(reverse("catalog:api_book_detail", args=[12345]))
    assert response.status_code == 404


async def test_catalog_stats_api(async_client):
    category = await sync_to_async(CategoryFactory)(name="Stats")
    await sync_to_async(BookFactory)(category=category, price="10.00", stock=2)
    await sync_to_async(BookFactory)(category=category, price="20.00", stock=0)
    data = json.loads((await async_client.get(reverse("catalog:api_catalog_stats"))).content)
    assert data["books"] == 2 and data["in_stock"] == 1 and data["has_sold_out"] is True
    assert data["categories"] == [{
        "name": "Stats", "books": 2, "available": 1, "total_stock": 2, "average_price": "15.00",
    }]


async def test_catalog_stats_api_empty_catalog(async_client):
    data = json.loads((await async_client.get(reverse("catalog:api_catalog_stats"))).content)
    assert data == {"books": 0, "in_stock": 0, "has_sold_out": False, "categories": []}


async def test_my_orders_api_requires_authentication(async_client):
    response = await async_client.get(reverse("catalog:api_my_orders"))
    assert response.status_code == 401


async def test_my_orders_api_returns_only_own_orders(async_client):
    order = await sync_to_async(OrderFactory)()
    await sync_to_async(OrderItemFactory)(order=order, quantity=2, unit_price="5.00")
    await sync_to_async(OrderFactory)()  # somebody else's order
    user = await sync_to_async(lambda: order.user)()
    await async_client.aforce_login(user)
    data = json.loads((await async_client.get(reverse("catalog:api_my_orders"))).content)
    assert data["count"] == 1
    assert data["results"][0] == {"id": str(order.pk), "email": order.email, "paid": False, "total": "10.00"}


async def test_async_views_reject_post(async_client):
    assert (await async_client.post(reverse("catalog:api_catalog_stats"))).status_code == 405


async def test_async_error_message_is_translated(async_client):
    response = await async_client.get(reverse("catalog:api_my_orders"), headers={"accept-language": "en"})
    assert json.loads(response.content)["detail"] == "Authentication required."
    response = await async_client.get(reverse("catalog:api_my_orders"), headers={"accept-language": "uk"})
    assert json.loads(response.content)["detail"] == "Потрібна автентифікація."
