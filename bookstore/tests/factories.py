from datetime import timedelta
from decimal import Decimal

import factory
from django.contrib.auth import get_user_model
from django.utils import timezone
from factory.django import DjangoModelFactory

from accounts.models import Address
from auctions.models import Lot
from catalog.models import (
    Author, Book, Category, DeliveryMethod, LoyaltyTier, News, Offer, Order, OrderItem, OrderStatusHistory, PromoCode,
    Promotion, Publisher,
)

TEST_PASSWORD = "S3cure-pass-for-tests"


class UserFactory(DjangoModelFactory):
    class Meta:
        model = get_user_model()

    username = factory.Sequence(lambda n: f"user{n}")
    email = factory.LazyAttribute(lambda o: f"{o.username}@example.com")
    password = factory.django.Password(TEST_PASSWORD)


class StaffFactory(UserFactory):
    is_staff = True


class AdminFactory(StaffFactory):
    is_superuser = True


class CategoryFactory(DjangoModelFactory):
    class Meta:
        model = Category

    name = factory.Sequence(lambda n: f"Category {n}")
    slug = factory.Sequence(lambda n: f"category-{n}")


class AuthorFactory(DjangoModelFactory):
    class Meta:
        model = Author

    name = factory.Sequence(lambda n: f"Author {n}")


class PublisherFactory(DjangoModelFactory):
    class Meta:
        model = Publisher

    name = factory.Sequence(lambda n: f"Publisher {n}")


class BookFactory(DjangoModelFactory):
    """``author="Name"`` is a shortcut for a book with one author; ``author=None`` leaves it without any."""

    class Meta:
        model = Book

    title = factory.Sequence(lambda n: f"Book {n}")
    author = factory.Faker("name")
    price = Decimal("100.00")
    stock = 5
    description = factory.Faker("sentence")
    category = factory.SubFactory(CategoryFactory)

    @classmethod
    def _build(cls, model_class, *args, author=None, **kwargs):
        return super()._build(model_class, *args, **kwargs)

    @classmethod
    def _create(cls, model_class, *args, author=None, **kwargs):
        book = super()._create(model_class, *args, **kwargs)
        if author:
            book.authors.add(Author.objects.filter(name=author).first() or Author.objects.create(name=author))
        return book


class EbookFactory(BookFactory):
    """A book that is sold on paper and as an e-book."""

    ebook_price = Decimal("60.00")
    ebook_file = factory.django.FileField(filename="book.txt", data=b"Book 1")


class AddressFactory(DjangoModelFactory):
    class Meta:
        model = Address

    user = factory.SubFactory(UserFactory)
    recipient = "Леся Українка"
    phone = "+380441234567"
    city = "Київ"
    street = "вул. Саксаганського, 97"


class DeliveryMethodFactory(DjangoModelFactory):
    class Meta:
        model = DeliveryMethod

    name = factory.Sequence(lambda n: f"Delivery {n}")
    price = Decimal("80.00")


class PromoCodeFactory(DjangoModelFactory):
    class Meta:
        model = PromoCode

    code = factory.Sequence(lambda n: f"PROMO{n}")
    value = Decimal("10")


class PromotionFactory(DjangoModelFactory):
    """``books=[...]`` and ``categories=[...]`` choose what is on sale."""

    class Meta:
        model = Promotion
        skip_postgeneration_save = True

    name = factory.Sequence(lambda n: f"Promotion {n}")
    percent = 20

    @factory.post_generation
    def books(self, create, extracted, **kwargs):
        if create:
            self.books.set(extracted or [])

    @factory.post_generation
    def categories(self, create, extracted, **kwargs):
        if create:
            self.categories.set(extracted or [])


class NewsFactory(DjangoModelFactory):
    class Meta:
        model = News

    title = factory.Sequence(lambda n: f"News {n}")
    text = "Text"


class OfferFactory(DjangoModelFactory):
    class Meta:
        model = Offer

    title = factory.Sequence(lambda n: f"Offer {n}")
    slug = factory.Sequence(lambda n: f"offer-{n}")
    text = "Text"


class LotFactory(DjangoModelFactory):
    """A draft that takes entries for a day; the bidding lasts one more day."""

    class Meta:
        model = Lot

    book = factory.SubFactory(BookFactory, stock=1)
    min_bid = Decimal("1000.00")
    step_kind = Lot.StepKind.PERCENT
    step_value = Decimal("5")
    entries_from = factory.LazyFunction(lambda: timezone.now() - timedelta(minutes=1))
    entries_until = factory.LazyAttribute(lambda o: o.entries_from + timedelta(days=1))
    starts_at = factory.LazyAttribute(lambda o: o.entries_until)
    ends_at = factory.LazyAttribute(lambda o: o.starts_at + timedelta(days=1))


class LoyaltyTierFactory(DjangoModelFactory):
    class Meta:
        model = LoyaltyTier

    min_total = Decimal("1000")
    percent = 1


class OrderFactory(DjangoModelFactory):
    class Meta:
        model = Order

    user = factory.SubFactory(UserFactory)
    email = factory.LazyAttribute(lambda o: o.user.email)


class OrderItemFactory(DjangoModelFactory):
    class Meta:
        model = OrderItem

    order = factory.SubFactory(OrderFactory)
    book = factory.SubFactory(BookFactory)
    title = factory.LazyAttribute(lambda o: o.book.title)
    quantity = 1
    unit_price = factory.LazyAttribute(lambda o: o.book.price)


class PaidOrderFactory(OrderFactory):
    status = Order.Status.PAID
    paid_at = factory.LazyFunction(timezone.now)


class DeliveredOrderFactory(PaidOrderFactory):
    """Pass ``delivered=<datetime>`` for an earlier delivery; add the books with ``OrderItemFactory``."""

    status = Order.Status.DELIVERED

    @factory.post_generation
    def delivered(self, create, extracted, **kwargs):
        OrderStatusHistory.objects.create(
            order=self, status=Order.Status.DELIVERED, created_at=extracted or timezone.now(),
        )
