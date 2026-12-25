"""News: what is shown, how a guest and a customer close it, the page of news and the API."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from catalog.models import ClosedNews, News

from .factories import TEST_PASSWORD, NewsFactory, StaffFactory, UserFactory

pytestmark = pytest.mark.django_db
HOME, PAGE, API = reverse("catalog:book_list"), reverse("catalog:news_list"), "/api/v1/news/"


def days(count):
    return timezone.now() + timedelta(days=count)


def shown(client, url=HOME):
    return [news.title for news in client.get(url).context["menu_news"]()]


def close(client, news, **data):
    return client.post(reverse("catalog:news_close", args=[news.pk]), data)


@pytest.fixture
def periods():
    NewsFactory(title="future", starts_at=days(1))
    NewsFactory(title="off", is_active=False)
    NewsFactory(title="ended", starts_at=days(-3), ends_at=days(-1))
    NewsFactory(title="running", starts_at=days(-2), ends_at=days(1))


def test_only_running_news_are_under_the_header(client, periods):
    assert shown(client) == ["running"]
    html = client.get(PAGE).content.decode()
    assert 'id="news"' in html and html.index("running") < html.index("ended")
    assert "future" not in html and ">off<" not in html


def test_three_newest_are_shown_and_closing_one_reveals_the_next(client):
    news = [NewsFactory(title=str(number), starts_at=days(-number)) for number in range(1, 5)]
    assert shown(client) == ["1", "2", "3"]
    close(client, news[0])
    assert shown(client) == ["2", "3", "4"]


def test_guest_closes_only_for_themself(client):
    news = NewsFactory()
    assert close(client, news, next="/cart/").url == "/cart/"
    close(client, news)  # a repeated click is fine
    assert shown(client) == [] and shown(client, "/cart/") == []
    assert 'id="news"' not in client.get(HOME).content.decode()
    assert news.title in client.get(PAGE).content.decode()
    assert shown(Client()) == [news.title]
    assert not ClosedNews.objects.exists()


def test_customer_closes_on_every_device(auth_client, user):
    news = NewsFactory()
    close(auth_client, news)
    close(auth_client, news)
    other_device, stranger = Client(), Client()
    other_device.force_login(user)
    stranger.force_login(UserFactory())
    assert shown(other_device) == [] and shown(stranger) == [news.title]


def test_guest_choice_moves_to_the_account(client, user):
    closed, deleted, opened = NewsFactory(), NewsFactory(), NewsFactory()
    close(client, closed)
    close(client, deleted)
    deleted.delete()
    client.post(reverse("accounts:login"), {"username": user.username, "password": TEST_PASSWORD})
    assert shown(client) == [opened.title]
    assert list(ClosedNews.objects.values_list("user", "news")) == [(user.pk, closed.pk)]


def test_close_accepts_only_post_a_published_news_and_a_local_address(client, periods):
    news = News.objects.get(title="running")
    assert client.get(reverse("catalog:news_close", args=[news.pk])).status_code == 405
    assert close(client, News.objects.get(title="future")).status_code == 404
    assert close(client, news, next="https://evil.example/").url == PAGE
    assert Client(enforce_csrf_checks=True).post(reverse("catalog:news_close", args=[news.pk])).status_code == 403


def test_text_is_translated_linked_and_escaped(client):
    NewsFactory(title="Новина", title_en="Fresh", text="<script>x</script>\nhttps://example.com")
    html = client.get(HOME).content.decode()
    assert "<script>x" not in html and "&lt;script&gt;" in html and 'href="https://example.com"' in html
    client.cookies["django_language"] = "en"
    assert "Fresh" in client.get(HOME).content.decode()


def test_page_is_empty_and_paginated(client):
    assert "Новин поки немає" in client.get(PAGE).content.decode()
    NewsFactory.create_batch(11)
    assert len(client.get(PAGE, {"page": 2}).context["news_list"]) == 1


def test_managers_write_news_in_the_admin(client):
    manager = StaffFactory()
    manager.groups.add(Group.objects.get(name="Order managers"))
    client.force_login(manager)
    news = NewsFactory(title="Знижки")
    close(client, news)
    assert "Знижки" in client.get(reverse("admin:catalog_news_changelist")).content.decode()
    data = {"title": "Нова", "text": "Текст", "starts_at_0": "02.01.2026", "starts_at_1": "10:00",
            "ends_at_0": "01.01.2026", "ends_at_1": "10:00", "is_active": "on"}
    url = reverse("admin:catalog_news_add")
    assert "Кінець періоду" in client.post(url, data).content.decode()
    assert client.post(url, data | {"ends_at_0": "", "ends_at_1": ""}).status_code == 302
    assert News.objects.filter(title="Нова").exists()


def test_api_for_visitors_and_customers(user, periods):
    guest, customer = APIClient(), APIClient()
    customer.force_authenticate(user)
    assert [row["title"] for row in guest.get(API).data["results"]] == ["running", "ended"]
    url = f"{API}{News.objects.get(title='running').pk}/"
    assert guest.post(url + "close/").status_code == 401
    assert guest.post(API, {}).status_code == 401 and customer.post(API, {}).status_code == 403
    assert customer.get(url).data["closed"] is False
    assert [customer.post(url + "close/").status_code for _ in range(2)] == [204, 204]
    assert customer.get(url).data["closed"] is True and guest.get(url).data["closed"] is False
    assert customer.get(API, {"closed": "false"}).data["count"] == 1
    assert customer.get(API, {"running": "true"}).data["count"] == 1
    hidden = News.objects.get(title="future").pk
    assert customer.post(f"{API}{hidden}/close/").status_code == 404


def test_api_for_staff(periods):
    manager = StaffFactory()
    manager.groups.add(Group.objects.get(name="Order managers"))
    api = APIClient()
    api.force_authenticate(manager)
    assert api.get(API).data["count"] == 4
    row = {"title": "Нова", "text": "Текст", "starts_at": "2026-01-02T10:00Z", "ends_at": "2026-01-01T10:00Z"}
    assert "ends_at" in api.post(API, row).data
    created = api.post(API, row | {"ends_at": "2026-01-03T10:00Z"})
    assert created.status_code == 201 and created.data["is_active"] is True
    assert api.delete(f"{API}{created.data['id']}/").status_code == 204
