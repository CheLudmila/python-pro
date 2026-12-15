"""Model tests drafted with AI (Claude), then reviewed and modified by hand.

Covers ``Category``, ``Book`` and ``Order``/``OrderItem`` (catalog/models.py).
"""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from catalog.models import Book, Category, Order, OrderItem

from .factories import BookFactory, CategoryFactory, OrderFactory, OrderItemFactory

pytestmark = pytest.mark.django_db


# ---- Category ---------------------------------------------------------------

def test_category_full_clean_accepts_valid_data():
    # Generated with AI, reviewed and modified
    Category(name="Poetry", slug="poetry").full_clean()


def test_category_full_clean_rejects_invalid_slug():
    # Generated with AI, reviewed and modified
    with pytest.raises(ValidationError) as exc:
        Category(name="Poetry", slug="not a slug!").full_clean()
    assert "slug" in exc.value.message_dict


def test_category_full_clean_rejects_duplicate_slug():
    # Generated with AI, reviewed and modified
    CategoryFactory(slug="dup")
    with pytest.raises(ValidationError) as exc:
        Category(name="Other", slug="dup").full_clean()
    assert "slug" in exc.value.message_dict


def test_category_books_related_name():
    # Generated with AI, reviewed and modified
    category = CategoryFactory()
    BookFactory.create_batch(2, category=category)
    assert category.books.count() == 2


def test_category_ordering_ties_are_broken_by_pk():
    # Generated with AI, reviewed and modified
    first = CategoryFactory(name="Same", slug="a")
    second = CategoryFactory(name="Same", slug="b")
    assert list(Category.objects.all()) == [first, second]


# ---- Book -------------------------------------------------------------------

def test_book_defaults():
    # Generated with AI, reviewed and modified
    book = Book.objects.create(title="T", author="A", price="1.00", category=CategoryFactory())
    assert book.stock == 0
    assert book.description == ""


def test_book_full_clean_rejects_negative_price():
    # Generated with AI, reviewed and modified
    with pytest.raises(ValidationError) as exc:
        BookFactory.build(price=Decimal("-0.01"), category=CategoryFactory()).full_clean()
    assert "price" in exc.value.message_dict


def test_book_full_clean_rejects_too_many_decimal_places():
    # Generated with AI, reviewed and modified
    with pytest.raises(ValidationError) as exc:
        BookFactory.build(price=Decimal("1.234"), category=CategoryFactory()).full_clean()
    assert "price" in exc.value.message_dict


def test_book_full_clean_rejects_negative_stock():
    # Generated with AI, reviewed and modified
    with pytest.raises(ValidationError):
        BookFactory.build(stock=-1, category=CategoryFactory()).full_clean()


def test_book_default_ordering_is_by_title():
    # Generated with AI, reviewed and modified
    BookFactory(title="Banana")
    BookFactory(title="Apple")
    assert [b.title for b in Book.objects.all()] == ["Apple", "Banana"]


@pytest.mark.parametrize("field, limit", [("title", 255), ("author", 255)])
def test_book_text_fields_enforce_max_length(field, limit):
    # Generated with AI, reviewed and modified
    with pytest.raises(ValidationError) as exc:
        BookFactory.build(**{field: "x" * (limit + 1)}, category=CategoryFactory()).full_clean()
    assert field in exc.value.message_dict


# ---- Order / OrderItem ------------------------------------------------------

def test_order_defaults_are_unpaid_with_timestamp():
    # Generated with AI, reviewed and modified
    order = OrderFactory()
    assert order.paid_at is None
    assert order.created_at is not None
    assert order.stripe_session_id is None


def test_order_stripe_session_id_is_unique_but_nullable():
    # Generated with AI, reviewed and modified
    OrderFactory(stripe_session_id=None)
    OrderFactory(stripe_session_id=None)  # several NULLs are fine
    OrderFactory(stripe_session_id="cs_1")
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        OrderFactory(stripe_session_id="cs_1")


def test_orders_are_listed_newest_first():
    # Generated with AI, reviewed and modified
    old = OrderFactory()
    new = OrderFactory()
    assert list(Order.objects.all()) == [new, old]


def test_order_total_ignores_other_orders():
    # Generated with AI, reviewed and modified
    mine, other = OrderFactory(), OrderFactory()
    OrderItemFactory(order=mine, quantity=2, unit_price="3.00")
    OrderItemFactory(order=other, quantity=9, unit_price="9.00")
    assert mine.total == Decimal("6.00")


def test_deleting_order_cascades_to_items():
    # Generated with AI, reviewed and modified
    order = OrderFactory()
    OrderItemFactory.create_batch(2, order=order)
    order.delete()
    assert OrderItem.objects.count() == 0


def test_order_item_keeps_title_and_price_snapshot_when_book_changes():
    # Generated with AI, reviewed and modified
    item = OrderItemFactory(unit_price="10.00")
    snapshot_title = item.title
    Book.objects.filter(pk=item.book_id).update(title="Renamed", price="99.00")
    item.refresh_from_db()
    assert item.title == snapshot_title
    assert item.unit_price == Decimal("10.00")


def test_order_item_negative_price_violates_constraint():
    # Generated with AI, reviewed and modified
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        OrderItemFactory(unit_price=Decimal("-1.00"))
