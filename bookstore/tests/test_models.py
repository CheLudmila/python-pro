from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.utils import translation

from catalog.models import Book, Category, Order, OrderItem
from catalog.queries import available_books, category_statistics, search_books

from .factories import BookFactory, CategoryFactory, OrderFactory, OrderItemFactory, UserFactory

pytestmark = pytest.mark.django_db


def test_category_str_and_default_ordering():
    CategoryFactory(name="Zebra", slug="zebra")
    CategoryFactory(name="Alpha", slug="alpha")
    assert [str(c) for c in Category.objects.all()] == ["Alpha", "Zebra"]


def test_category_slug_is_unique():
    CategoryFactory(slug="same")
    with pytest.raises(IntegrityError), transaction.atomic():
        CategoryFactory(slug="same")


def test_book_str_contains_title_and_author():
    book = BookFactory(title="Dune", author="Frank Herbert")
    assert str(book) == "Dune — Frank Herbert"


def test_book_check_constraints_reject_negative_values():
    with pytest.raises(IntegrityError), transaction.atomic():
        BookFactory(price=Decimal("-1.00"))
    book = BookFactory(stock=0)
    with pytest.raises(IntegrityError), transaction.atomic():
        Book.objects.filter(pk=book.pk).update(stock=-1)


def test_category_with_books_is_protected_from_deletion():
    book = BookFactory()
    with pytest.raises(ProtectedError):
        book.category.delete()


def test_order_total_sums_items():
    order = OrderFactory()
    OrderItemFactory(order=order, quantity=2, unit_price=Decimal("10.50"))
    OrderItemFactory(order=order, quantity=1, unit_price=Decimal("4.00"))
    assert order.total == Decimal("25.00")


def test_empty_order_total_is_zero():
    assert OrderFactory().total == Decimal("0.00")


def test_order_item_total_and_book_set_null_on_delete():
    item = OrderItemFactory(quantity=3, unit_price=Decimal("7.00"))
    assert item.total == Decimal("21.00")
    item.book.delete()
    item.refresh_from_db()
    assert item.book is None
    assert item.title


def test_order_item_quantity_must_be_positive():
    with pytest.raises(IntegrityError), transaction.atomic():
        OrderItemFactory(quantity=0)


def test_order_uses_uuid_primary_key_and_str():
    order = OrderFactory()
    assert len(str(order.pk)) == 36
    assert str(order) == str(order.pk)


def test_user_model_is_custom():
    user = UserFactory(username="reader")
    assert user._meta.label == "accounts.User"
    assert user.check_password("S3cure-pass-for-tests")


@pytest.mark.parametrize("lang, expected", [("uk", "Книга"), ("en", "Book")])
def test_model_verbose_names_are_translated(lang, expected):
    with translation.override(lang):
        assert str(Book._meta.verbose_name) == expected


@pytest.mark.parametrize("lang, expected", [("uk", "Ціна, грн"), ("en", "Price, UAH")])
def test_model_field_labels_are_translated(lang, expected):
    with translation.override(lang):
        assert str(Book._meta.get_field("price").verbose_name) == expected


def test_search_books_matches_title_or_author_case_insensitive():
    BookFactory(title="Django Unchained", author="X")
    BookFactory(title="Other", author="Jango DJANGO")
    BookFactory(title="Nothing", author="Nobody")
    assert search_books("django").count() == 2


def test_available_books_filters_stock_and_price():
    BookFactory(stock=0, price="10.00")
    cheap = BookFactory(stock=1, price="10.00")
    BookFactory(stock=1, price="99.00")
    assert list(available_books(max_price=Decimal("50"))) == [cheap]
    assert available_books().count() == 2


def test_category_statistics_annotations():
    category = CategoryFactory()
    BookFactory(category=category, price="10.00", stock=2)
    BookFactory(category=category, price="20.00", stock=0)
    stats = category_statistics().get(pk=category.pk)
    assert stats.book_count == 2
    assert stats.available_count == 1
    assert stats.total_stock == 2
    assert stats.average_price == Decimal("15.00")


def test_order_item_queryset_count_matches_factory():
    order = OrderFactory()
    OrderItemFactory.create_batch(3, order=order)
    assert OrderItem.objects.filter(order=order).count() == 3
    assert Order.objects.count() == 1
