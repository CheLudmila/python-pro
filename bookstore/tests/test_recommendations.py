"""Books offered on the page of another book: bought together and similar."""

from decimal import Decimal

import pytest
from django.urls import reverse

from catalog.models import Order
from catalog.recommendations import LIMIT, bought_together, recommendations, similar_books

from .factories import (
    AuthorFactory, BookFactory, EbookFactory, OrderFactory, OrderItemFactory, PaidOrderFactory,
    PromotionFactory, UserFactory,
)

pytestmark = pytest.mark.django_db


def buy(*books, times=1, factory=PaidOrderFactory, **fields):
    """``times`` orders with these books, each of a new buyer unless ``user`` is given."""
    for _number in range(times):
        order = factory(**fields)
        for book in books:
            OrderItemFactory(order=order, book=book)


def test_more_buyers_come_first(book):
    rare, popular = BookFactory(), BookFactory()
    buy(book, rare, times=2)
    buy(book, popular, times=3)
    assert bought_together(book) == [popular, rare]


def test_one_buyer_is_not_enough_even_with_many_orders(book):
    buy(book, BookFactory(), times=3, user=UserFactory())
    assert bought_together(book) == []


def test_books_from_other_orders_are_not_offered(book):
    other = BookFactory()
    buy(book, times=2)
    buy(other, times=2)
    assert bought_together(book) == []


def test_unpaid_and_cancelled_orders_do_not_count(book):
    other = BookFactory()
    buy(book, other, times=2, factory=OrderFactory)
    buy(book, other, times=2, status=Order.Status.CANCELLED)
    assert bought_together(book) == []


def test_only_books_that_can_be_bought_are_offered(book):
    sold_out, ebook = BookFactory(stock=0, category=book.category), EbookFactory(stock=0, category=book.category)
    assert similar_books(book) == [ebook]
    buy(book, sold_out, ebook, times=2)
    assert bought_together(book) == [ebook]


def test_sold_out_books_do_not_take_places(book):
    sold_out, others = [BookFactory(stock=0) for _ in range(LIMIT)], [BookFactory() for _ in range(LIMIT + 1)]
    buy(book, *sold_out, times=3)
    buy(book, *others, times=2)
    assert bought_together(book) == others[:LIMIT]


def test_similar_books_start_with_the_same_author(book):
    neighbour = BookFactory(title="A", category=book.category)
    other_genre = BookFactory(title="B", author="Guido")
    closest = BookFactory(title="C", author="Guido", category=book.category)
    BookFactory()  # nothing in common
    assert similar_books(book) == [closest, other_genre, neighbour]


def test_the_same_language_goes_before_the_title(category):
    book = BookFactory(category=category, language="en")
    BookFactory(title="A", category=category, language="uk")
    english = BookFactory(title="B", category=category, language="en")
    assert similar_books(book)[0] == english


def test_two_shared_authors_do_not_repeat_a_book(book):
    second = AuthorFactory()
    other = BookFactory(author="Guido")
    book.authors.add(second)
    other.authors.add(second)
    assert similar_books(book) == [other]


def test_a_book_is_offered_once(book):
    other = BookFactory(author="Guido", category=book.category)
    buy(book, other, times=2)
    assert recommendations(book) == {"bought_together": [other], "similar": []}


def test_page_shows_both_blocks_with_sale_prices(client, book):
    together, similar = BookFactory(title="Together"), BookFactory(title="Alike", category=book.category)
    PromotionFactory(books=[together], percent=20)
    buy(book, together, times=2)
    response = client.get(reverse("catalog:book_detail", args=[book.pk]))
    html = response.content.decode()
    assert "Разом із цією книгою купують" in html and "Схожі книги" in html
    assert response.context["bought_together"] == [together]
    assert response.context["similar"] == [similar]
    assert response.context["bought_together"][0].sale_price == Decimal("80.00")


def test_page_without_recommendations_has_no_empty_blocks(client, book):
    html = client.get(reverse("catalog:book_detail", args=[book.pk])).content.decode()
    assert 'id="bought-together"' not in html and 'id="similar-books"' not in html


def test_queries_do_not_depend_on_the_number_of_books(client, book, django_assert_num_queries):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    url = reverse("catalog:book_detail", args=[book.pk])
    buy(book, BookFactory(), times=2)
    BookFactory(category=book.category)
    client.get(url)
    with CaptureQueriesContext(connection) as one:
        client.get(url)
    buy(book, BookFactory(), BookFactory(), times=2)
    BookFactory.create_batch(2, category=book.category)
    with django_assert_num_queries(len(one)):
        client.get(url)


def test_api_returns_the_same_books(client, book):
    together, similar = BookFactory(), BookFactory(category=book.category)
    buy(book, together, times=2)
    data = client.get(f"/api/v1/books/{book.pk}/recommendations/").json()
    assert [item["id"] for item in data["bought_together"]] == [together.pk]
    assert [item["id"] for item in data["similar"]] == [similar.pk]


def test_api_answers_404_for_an_unknown_book(client):
    assert client.get("/api/v1/books/999/recommendations/").status_code == 404
