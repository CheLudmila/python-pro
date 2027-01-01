"""Addresses, async views and the debug toolbar."""

import inspect

import pytest
from django.urls import reverse

from catalog import async_views
from config.middleware import show_toolbar


def test_url_name():
    assert reverse("catalog:dashboard") == "/reports/dashboard/"


@pytest.mark.parametrize("view", [
    async_views.book_search_api, async_views.book_detail_api,
    async_views.catalog_stats_api, async_views.my_orders_api,
])
def test_views_are_coroutine_functions(view):
    assert inspect.iscoroutinefunction(view)


def test_debug_toolbar_is_hidden_on_api_pages(rf, settings):
    settings.DEBUG = True
    settings.INTERNAL_IPS = ["127.0.0.1"]
    assert show_toolbar(rf.get("/"))
    assert not show_toolbar(rf.get("/api/docs/"))
