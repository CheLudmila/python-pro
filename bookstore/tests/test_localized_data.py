"""Books, authors and categories are shown in the language of the page."""

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import translation

from catalog.models import OrderItem
from catalog.orders import change_status

from .factories import AuthorFactory, BookFactory, CategoryFactory, OrderFactory, OrderItemFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def kobzar():
    author = AuthorFactory(name="Тарас Шевченко", name_en="Taras Shevchenko", bio="Поет", bio_en="A poet")
    book = BookFactory(
        title="Кобзар", title_en="Kobzar", description="Вірші", description_en="Poems", stock=5,
        category=CategoryFactory(name="Класика", name_en="Classics", slug="classics"),
    )
    book.authors.set([author])
    return book


def page(client, url, lang):
    return client.get(url, headers={"accept-language": lang}).content.decode()


@pytest.mark.parametrize("lang, shown, hidden", [
    ("en", ["Kobzar", "Taras Shevchenko", "Classics"], ["Кобзар", "Тарас Шевченко", "Класика"]),
    ("uk", ["Кобзар", "Тарас Шевченко", "Класика"], ["Kobzar", "Taras Shevchenko", "Classics"]),
])
def test_pages_use_the_language_of_the_visitor(client, kobzar, lang, shown, hidden):
    for url in ("/", "/?category=classics", reverse("catalog:book_detail", args=[kobzar.pk])):
        html = page(client, url, lang)
        assert all(text in html for text in shown), url
        assert not any(text in html for text in hidden), url
    author = page(client, reverse("catalog:author_detail", args=[kobzar.authors.get().pk]), lang)
    assert ("A poet" in author) == (lang == "en") and ("Поет" in author) == (lang == "uk")


@pytest.mark.parametrize("language, name", [("en", "Jane Austen"), ("uk", "Джейн Остін"), ("", "Джейн Остін")])
def test_book_in_english_names_its_author_in_english(client, language, name):
    author = AuthorFactory(name="Джейн Остін", name_en="Jane Austen")
    book = BookFactory(title="Emma", language=language)
    book.authors.set([author])
    for url in (reverse("catalog:author_detail", args=[author.pk]), reverse("catalog:book_detail", args=[book.pk])):
        html = page(client, url, "uk")
        assert f">{name}</" in html, url
    assert "<h1 class=\"mt-3\">Джейн Остін</h1>" in page(
        client, reverse("catalog:author_detail", args=[author.pk]), "uk",
    )


def test_author_without_an_english_name_stays_ukrainian(client):
    book = BookFactory(title="Emma", language="en", author="Без перекладу")
    assert "Без перекладу" in page(client, reverse("catalog:book_detail", args=[book.pk]), "uk")


def test_empty_english_text_is_replaced_with_the_ukrainian_one(client):
    book = BookFactory(title="Без перекладу")
    assert "Без перекладу" in page(client, reverse("catalog:book_detail", args=[book.pk]), "en")


@pytest.mark.parametrize("term", ["кобз", "kobz", "шевч", "shevch"])
def test_search_finds_a_book_in_both_languages(client, kobzar, term):
    BookFactory(title="Інша")
    for lang in ("uk", "en"):
        response = client.get("/", {"q": term}, headers={"accept-language": lang})
        assert list(response.context["books"]) == [kobzar]


def test_english_catalog_is_sorted_by_english_titles(client):
    last, first = BookFactory(title="Абетка", title_en="Zebra"), BookFactory(title="Яблуко", title_en="Apple")
    for lang, books in (("uk", [last, first]), ("en", [first, last])):
        assert list(client.get("/", headers={"accept-language": lang}).context["books"]) == books


def test_order_keeps_both_titles(auth_client, user, kobzar, django_capture_on_commit_callbacks):
    auth_client.post(reverse("catalog:cart_add", args=[kobzar.pk]), {"quantity": 1})
    auth_client.post(reverse("catalog:checkout"), {"email": user.email})
    item = OrderItem.objects.get()
    assert (item.title, item.title_en) == ("Кобзар", "Kobzar")
    url = reverse("catalog:order_detail", args=[item.order_id])
    assert "Kobzar" in page(auth_client, url, "en") and "Кобзар" in page(auth_client, url, "uk")


def test_email_uses_the_language_of_the_order(user, kobzar, django_capture_on_commit_callbacks):
    order = OrderFactory(user=user, language="en")
    OrderItemFactory(order=order, book=kobzar, title="Кобзар", title_en="Kobzar")
    with translation.override("uk"), django_capture_on_commit_callbacks(execute=True):
        change_status(order, "paid")
    assert "Kobzar" in mail.outbox[-1].body and "Кобзар" not in mail.outbox[-1].body


def test_api_returns_both_languages(client, kobzar):
    data = client.get(f"/api/v1/books/{kobzar.pk}/", headers={"accept-language": "en"}).json()
    assert (data["title"], data["title_en"]) == ("Кобзар", "Kobzar")
    assert data["author"] == "Тарас Шевченко" and data["authors"][0]["name_en"] == "Taras Shevchenko"
    assert data["category"]["name_en"] == "Classics"
