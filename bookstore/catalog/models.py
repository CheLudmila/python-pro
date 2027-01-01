import os
import uuid
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models.fields.files import FieldFile
from django.db.models.functions import Coalesce, Round
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format, number_format
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _

from .fields import ISBNField
from .localized import local

MAX_COVER_SIZE = 2 * 1024 * 1024
MAX_IMAGE_SIZE = 5 * 1024 * 1024
MAX_EBOOK_SIZE = 20 * 1024 * 1024
EBOOK_FORMATS = ["epub", "fb2", "mobi", "pdf", "txt"]
EBOOK_INCOMPLETE = _("Enter both the price and the file of the e-book or neither of them.")


def reduced(amount, percent):
    """The amount after a discount of ``percent``, rounded to a kopiyka."""
    return (amount * (100 - percent) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)


def validate_publication_year(year):
    """Next year is allowed: publishers announce books in advance."""
    if year > timezone.localdate().year + 1:
        raise ValidationError(_("The publication year is too far in the future."), code="year_in_future")


def validate_cover_size(file):
    if file.size > MAX_COVER_SIZE:
        raise ValidationError(_("The cover must not be larger than 2 MB."), code="cover_too_large")


def validate_image_size(file):
    if file.size > MAX_IMAGE_SIZE:
        raise ValidationError(_("The picture must not be larger than 5 MB."), code="image_too_large")


def validate_ebook_size(file):
    if file.size > MAX_EBOOK_SIZE:
        raise ValidationError(_("The e-book must not be larger than 20 MB."), code="ebook_too_large")


class PrivateStorage(FileSystemStorage):
    """Files that are sold: nothing serves this folder, ``url()`` leads to a view for the staff."""

    @property
    def base_location(self):
        return settings.PRIVATE_ROOT

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    def url(self, name):
        return reverse("catalog:ebook_file", args=[name])


def private_storage():
    return PrivateStorage()


class Category(models.Model):
    name = models.CharField(_("Name"), max_length=150)
    name_en = models.CharField(_("Name in English"), max_length=150, blank=True)
    slug = models.SlugField(_("Slug"), max_length=150, unique=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = _("Category")
        verbose_name_plural = _("Categories")

    def __str__(self):
        return local(self, "name")


class Author(models.Model):
    name = models.CharField(_("Full name"), max_length=255, db_index=True)
    name_en = models.CharField(_("Full name in English"), max_length=255, blank=True)
    bio = models.TextField(_("Biography"), blank=True)
    bio_en = models.TextField(_("Biography in English"), blank=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = _("Author")
        verbose_name_plural = _("Authors")

    def __str__(self):
        return local(self, "name")


class Publisher(models.Model):
    name = models.CharField(_("Name"), max_length=255, unique=True)
    name_en = models.CharField(_("Name in English"), max_length=255, blank=True)
    description = models.TextField(_("Description"), blank=True)
    description_en = models.TextField(_("Description in English"), blank=True)
    website = models.URLField(_("Website"), blank=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = _("Publisher")
        verbose_name_plural = _("Publishers")

    def __str__(self):
        return local(self, "name")


class BookQuerySet(models.QuerySet):
    def with_ebook(self):
        return self.filter(ebook_price__isnull=False).exclude(ebook_file="")

    def with_related(self):
        """Load everything a book card or an API payload shows."""
        return self.select_related("category", "publisher").prefetch_related("authors").with_rating().with_sale()

    def with_sale(self):
        """Add ``sale``, the percent of the best running promotion (0 without one), and ``final_price``."""
        promotions = Promotion.objects.running().filter(
            models.Q(books=models.OuterRef("pk")) | models.Q(categories=models.OuterRef("category")),
        ).order_by("-percent")
        return self.annotate(sale=Coalesce(models.Subquery(promotions.values("percent")[:1]), 0)).annotate(
            final_price=models.ExpressionWrapper(
                # Rounded as whole kopiykas: SQLite counts in floats and would lose a half of a kopiyka.
                Round(models.F("price") * (100 - models.F("sale"))) / Decimal("100"),
                output_field=models.DecimalField(max_digits=10, decimal_places=2),
            ),
        )

    def with_rating(self):
        """Add ``average_rating`` (``None`` without reviews) and ``review_count``."""
        # Subqueries, because joining reviews would multiply rows when books are filtered by authors.
        reviews = Review.objects.filter(book=models.OuterRef("pk"), is_visible=True).order_by().values("book")
        return self.annotate(
            average_rating=models.Subquery(reviews.annotate(value=models.Avg("rating")).values("value")),
            review_count=Coalesce(
                models.Subquery(reviews.annotate(value=models.Count("pk")).values("value")), 0,
            ),
        )


class Ebook:
    """The electronic edition of a book. A cart sells it like a ``Book``: with the same price attributes."""

    electronic = True

    def __init__(self, book):
        self.book = book

    @property
    def price(self):
        return self.book.ebook_price if self.book.has_ebook else Decimal("0.00")

    @property
    def sale_percent(self):
        return self.book.sale_percent

    @property
    def sale_price(self):
        return reduced(self.price, self.sale_percent) if self.sale_percent else self.price


class Book(models.Model):
    electronic = False  # see ``Ebook``

    class Language(models.TextChoices):
        UKRAINIAN = "uk", _("Ukrainian")
        ENGLISH = "en", _("English")
        POLISH = "pl", _("Polish")
        GERMAN = "de", _("German")
        FRENCH = "fr", _("French")

    title = models.CharField(_("Title"), max_length=255)
    title_en = models.CharField(_("Title in English"), max_length=255, blank=True)
    authors = models.ManyToManyField(Author, verbose_name=_("Authors"), related_name="books")
    publisher = models.ForeignKey(
        Publisher, verbose_name=_("Publisher"), on_delete=models.PROTECT,
        related_name="books", null=True, blank=True,
    )
    isbn = ISBNField(_("ISBN"), max_length=13, unique=True, null=True, blank=True)
    year = models.PositiveSmallIntegerField(
        _("Publication year"), null=True, blank=True,
        validators=[MinValueValidator(1450), validate_publication_year],
    )
    language = models.CharField(_("Language"), max_length=2, choices=Language, blank=True)
    pages = models.PositiveIntegerField(
        _("Number of pages"), null=True, blank=True, validators=[MinValueValidator(1)],
    )
    cover = models.ImageField(
        _("Cover"), upload_to="covers/", blank=True, validators=[validate_cover_size],
    )
    price = models.DecimalField(
        _("Price, UAH"), max_digits=10, decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    description = models.TextField(_("Description"), blank=True)
    description_en = models.TextField(_("Description in English"), blank=True)
    stock = models.PositiveIntegerField(_("Stock"), default=0)
    ebook_price = models.DecimalField(
        _("E-book price, UAH"), max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text=_("The e-book is sold when it has both a price and a file."),
    )
    ebook_file = models.FileField(
        _("E-book file"), upload_to="ebooks/", storage=private_storage, blank=True,
        validators=[FileExtensionValidator(EBOOK_FORMATS), validate_ebook_size],
    )
    category = models.ForeignKey(
        Category, verbose_name=_("Category"), on_delete=models.PROTECT,
        related_name="books",
    )

    objects = BookQuerySet.as_manager()

    class Meta:
        ordering = ["title", "pk"]
        verbose_name = _("Book")
        verbose_name_plural = _("Books")
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="book_price_nonnegative"),
            models.CheckConstraint(condition=models.Q(stock__gte=0), name="book_stock_nonnegative"),
            models.CheckConstraint(
                condition=models.Q(ebook_price=None) | models.Q(ebook_price__gte=0),
                name="book_ebook_price_nonnegative",
            ),
        ]

    def __str__(self):
        title, authors = local(self, "title"), self.local_author_names
        return f"{title} — {authors}" if authors else title

    def clean(self):
        super().clean()
        if (self.ebook_price is None) != (not self.ebook_file):
            raise ValidationError(EBOOK_INCOMPLETE, code="ebook_incomplete")

    # Set to ``True`` when an editor did not touch the stock: the value in the database is kept,
    # because orders may have changed it since the book was loaded.
    keep_stock = False

    def save(self, *args, **kwargs):
        """Orders move the stock with ``update()``, so a difference found here is a manual change."""
        fields = kwargs.get("update_fields")
        if self._state.adding or (fields is not None and "stock" not in fields):
            return super().save(*args, **kwargs)
        with transaction.atomic():
            stock = Book.objects.select_for_update().filter(pk=self.pk).values_list("stock", flat=True).first()
            if self.keep_stock and stock is not None:
                self.stock = stock
            super().save(*args, **kwargs)
            if stock is not None and self.stock != stock:
                StockMovement.objects.create(
                    book=self, change=self.stock - stock, reason=StockMovement.Reason.MANUAL,
                )

    @property
    def promotion(self):
        """The best promotion running now or ``None``."""
        promotions = Promotion.objects.running().filter(models.Q(books=self.pk) | models.Q(categories=self.category_id))
        return promotions.order_by("-percent", "ends_at").first()

    @property
    def sale_percent(self):
        """Lists load it with ``with_sale()``; a single book asks the database once."""
        if "sale" not in self.__dict__:
            promotion = self.promotion if self.pk else None
            self.sale = promotion.percent if promotion else 0
        return self.sale

    @property
    def sale_price(self):
        """What the book costs now; the same as ``price`` when it is not on sale."""
        return reduced(self.price, self.sale_percent) if self.sale_percent else self.price

    @property
    def has_ebook(self):
        return self.ebook_price is not None and bool(self.ebook_file)

    @property
    def ebook_sale_price(self):
        """What the e-book costs now or ``None`` without one."""
        return Ebook(self).sale_price if self.has_ebook else None

    def edition(self, electronic):
        return Ebook(self) if electronic else self

    @property
    def author_names(self):
        """Comma-separated authors; uses ``prefetch_related("authors")`` when it was called."""
        return ", ".join(author.name for author in self.authors.all()) if self.pk else ""

    @property
    def local_author_names(self):
        """The same as the visitor sees them; the API always returns ``author_names``."""
        return ", ".join(name for _author, name in self.credits)

    @property
    def credits(self):
        """Authors with their names as printed on the book: a book in English has them in English in any language."""
        if not self.pk:
            return []
        english = self.language == self.Language.ENGLISH
        return [(author, (english and author.name_en) or str(author)) for author in self.authors.all()]


class Review(models.Model):
    """One review per user and book. The shop can hide a review; it then stops counting in the rating."""

    book = models.ForeignKey(Book, verbose_name=_("Book"), related_name="reviews", on_delete=models.CASCADE)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("Customer"), related_name="reviews", on_delete=models.CASCADE,
    )
    rating = models.PositiveSmallIntegerField(
        _("Rating"), validators=[MinValueValidator(1), MaxValueValidator(5)],
        choices=[(value, "★" * value) for value in range(5, 0, -1)],
    )
    text = models.TextField(_("Review"), max_length=2000, blank=True)
    is_visible = models.BooleanField(_("Visible"), default=True)
    created_at = models.DateTimeField(_("Created"), auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = _("Review")
        verbose_name_plural = _("Reviews")
        constraints = [
            models.UniqueConstraint(fields=["book", "user"], name="review_one_per_user"),
            models.CheckConstraint(condition=models.Q(rating__range=(1, 5)), name="review_rating_range"),
        ]

    def __str__(self):
        return f"{self.book_id}: {self.rating}/5"

    @property
    def author_name(self):
        return self.user.first_name or self.user.username

    @staticmethod
    def allowed(user, book):
        """Only a customer who has received the book may review it."""
        return Order.objects.filter(user=user, status=Order.Status.DELIVERED, items__book=book).exists()


class WishlistItem(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="wishlist", on_delete=models.CASCADE)
    book = models.ForeignKey(Book, related_name="wishlist_items", on_delete=models.CASCADE)
    created_at = models.DateTimeField(_("Date"), auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = _("Wishlist item")
        verbose_name_plural = _("Wishlist items")
        constraints = [models.UniqueConstraint(fields=["user", "book"], name="wishlist_unique_book")]

    def __str__(self):
        return f"{self.user_id}: {self.book_id}"


class StockAlert(models.Model):
    """A customer waits for a sold-out book; deleted when the e-mail is sent, see ``catalog.stock_alerts``."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="stock_alerts", on_delete=models.CASCADE)
    book = models.ForeignKey(Book, related_name="stock_alerts", on_delete=models.CASCADE)
    language = models.CharField(max_length=10, default="uk")
    created_at = models.DateTimeField(_("Date"), auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = _("Stock alert")
        verbose_name_plural = _("Stock alerts")
        constraints = [models.UniqueConstraint(fields=["user", "book"], name="stock_alert_unique_book")]

    def __str__(self):
        return f"{self.user_id}: {self.book_id}"


class PromotionQuerySet(models.QuerySet):
    def running(self):
        now = timezone.now()
        return self.filter(
            models.Q(starts_at=None) | models.Q(starts_at__lte=now),
            models.Q(ends_at=None) | models.Q(ends_at__gt=now), is_active=True,
        )


class Promotion(models.Model):
    """A sale of chosen books and whole categories. Of several promotions a book gets the largest one."""

    name = models.CharField(_("Name"), max_length=100, unique=True)
    name_en = models.CharField(_("Name in English"), max_length=100, blank=True)
    percent = models.PositiveSmallIntegerField(
        _("Discount, %"), validators=[MinValueValidator(1), MaxValueValidator(90)],
    )
    books = models.ManyToManyField(Book, verbose_name=_("Books"), related_name="promotions", blank=True)
    categories = models.ManyToManyField(
        Category, verbose_name=_("Categories"), related_name="promotions", blank=True,
        help_text=_("All books of these categories. A promotion without books and categories changes nothing."),
    )
    starts_at = models.DateTimeField(_("Valid from"), null=True, blank=True)
    ends_at = models.DateTimeField(_("Valid until"), null=True, blank=True)
    is_active = models.BooleanField(_("Active"), default=True)

    objects = PromotionQuerySet.as_manager()

    class Meta:
        ordering = ["name"]
        verbose_name = _("Promotion")
        verbose_name_plural = _("Promotions")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(percent__gte=1, percent__lte=90), name="promotion_percent_valid",
                violation_error_message=_("The discount must be between 1 and 90 percent."),
            ),
            models.CheckConstraint(
                condition=models.Q(starts_at=None) | models.Q(ends_at=None)
                | models.Q(ends_at__gt=models.F("starts_at")),
                name="promotion_period_valid",
                violation_error_message=_("The end of the period must be later than its start."),
            ),
        ]

    def __str__(self):
        return local(self, "name")


class NewsQuerySet(models.QuerySet):
    def published(self):
        """What visitors may read on the page of news, also after the end of the period."""
        return self.filter(is_active=True, starts_at__lte=timezone.now())

    def running(self):
        """What is shown under the header."""
        return self.published().filter(models.Q(ends_at=None) | models.Q(ends_at__gt=timezone.now()))


class News(models.Model):
    """A short message to all visitors. See ``catalog.news``."""

    title = models.CharField(_("Title"), max_length=150)
    title_en = models.CharField(_("Title in English"), max_length=150, blank=True)
    text = models.TextField(_("Text"), max_length=1000)
    text_en = models.TextField(_("Text in English"), max_length=1000, blank=True)
    starts_at = models.DateTimeField(_("Show from"), default=timezone.now)
    ends_at = models.DateTimeField(
        _("Show until"), null=True, blank=True,
        help_text=_("After that the news stays only on the page of news. Empty: until it is closed."),
    )
    is_active = models.BooleanField(_("Active"), default=True)

    objects = NewsQuerySet.as_manager()

    class Meta:
        ordering = ["-starts_at", "-pk"]
        verbose_name = _("News item")
        verbose_name_plural = _("News")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_at=None) | models.Q(ends_at__gt=models.F("starts_at")),
                name="news_period_valid",
                violation_error_message=_("The end of the period must be later than its start."),
            ),
        ]

    def __str__(self):
        return local(self, "title")


class ClosedNews(models.Model):
    """The user has closed the news and does not want to see it again."""

    news = models.ForeignKey(News, related_name="closed_by", on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="closed_news", on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["news", "user"], name="closed_news_once")]

    def __str__(self):
        return f"{self.user_id}: {self.news_id}"


class OfferQuerySet(models.QuerySet):
    def published(self):
        """Offers whose pages customers may open, also after the end. The promotion must have started too."""
        now = timezone.now()
        return self.select_related("promotion").filter(
            models.Q(promotion=None) | models.Q(promotion__starts_at=None) | models.Q(promotion__starts_at__lte=now),
            is_active=True, starts_at__lte=now,
        )

    def running(self):
        return self.published().filter(
            models.Q(ends_at=None) | models.Q(ends_at__gt=timezone.now()),
            models.Q(promotion=None) | models.Q(promotion__in=Promotion.objects.running()),
        )


class Offer(models.Model):
    """A marketing page. Its books and prices come from the promotion, see ``catalog.offers``."""

    title = models.CharField(_("Title"), max_length=150)
    title_en = models.CharField(_("Title in English"), max_length=150, blank=True)
    slug = models.SlugField(_("Slug"), max_length=150, unique=True, help_text=_("The address of the page."))
    text = models.TextField(_("Text"), max_length=5000)
    text_en = models.TextField(_("Text in English"), max_length=5000, blank=True)
    image = models.ImageField(_("Picture"), upload_to="offers/", blank=True, validators=[validate_image_size])
    promotion = models.ForeignKey(
        Promotion, verbose_name=_("Promotion"), related_name="offers", on_delete=models.SET_NULL,
        null=True, blank=True,
        help_text=_("Its books are shown on the page, and the offer ends together with it."),
    )
    starts_at = models.DateTimeField(_("Show from"), default=timezone.now)
    ends_at = models.DateTimeField(_("Show until"), null=True, blank=True)
    is_active = models.BooleanField(_("Active"), default=True)

    objects = OfferQuerySet.as_manager()

    class Meta:
        ordering = ["-starts_at", "-pk"]
        verbose_name = _("Offer")
        verbose_name_plural = _("Offers")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_at=None) | models.Q(ends_at__gt=models.F("starts_at")),
                name="offer_period_valid",
                violation_error_message=_("The end of the period must be later than its start."),
            ),
        ]

    def __str__(self):
        return local(self, "title")

    def get_absolute_url(self):
        return reverse("catalog:offer_detail", args=[self.slug])

    @cached_property
    def is_running(self):
        return Offer.objects.running().filter(pk=self.pk).exists()

    @property
    def last_day(self):
        """The earlier end of the offer and its promotion."""
        ends = [self.ends_at, self.promotion.ends_at if self.promotion else None]
        return min((end for end in ends if end), default=None)


class BonusQuerySet(models.QuerySet):
    def with_left(self):
        """Add ``left``: the amount without what live orders have used."""
        used = (
            BonusUse.objects.filter(bonus=models.OuterRef("pk")).exclude(order__status=Order.Status.CANCELLED)
            .order_by().values("bonus").annotate(sum=models.Sum("amount")).values("sum")
        )
        money = models.DecimalField(max_digits=10, decimal_places=2)
        return self.annotate(left=models.F("amount") - Coalesce(
            models.Subquery(used, output_field=money), Decimal("0"), output_field=money,
        ))


class Bonus(models.Model):
    """Money the shop gave a customer. See ``catalog.bonuses``."""

    class Kind(models.TextChoices):
        REVIEW = "review", _("For a review")
        BIRTHDAY = "birthday", _("Birthday gift")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("Customer"), related_name="bonuses", on_delete=models.CASCADE,
    )
    kind = models.CharField(_("Kind"), max_length=10, choices=Kind)
    book = models.ForeignKey(Book, verbose_name=_("Book"), on_delete=models.SET_NULL, null=True, blank=True)
    year = models.PositiveSmallIntegerField(_("Year"), null=True, blank=True)
    amount = models.DecimalField(_("Amount, UAH"), max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(_("Created"), auto_now_add=True)
    expires_at = models.DateTimeField(_("Valid until"))
    # The review has been hidden or deleted. What is already spent stays spent.
    is_revoked = models.BooleanField(_("Taken back"), default=False)

    objects = BonusQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = _("Bonus")
        verbose_name_plural = _("Bonuses")
        constraints = [
            models.UniqueConstraint(
                fields=["user", "book"], condition=models.Q(kind="review"), name="bonus_once_per_reviewed_book",
            ),
            models.UniqueConstraint(
                fields=["user", "year"], condition=models.Q(kind="birthday"), name="bonus_one_birthday_a_year",
            ),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="bonus_amount_positive"),
        ]

    def __str__(self):
        if self.kind == self.Kind.REVIEW and self.book:
            return _("For the review of “%(title)s”") % {"title": local(self.book, "title")}
        return str(self.get_kind_display())

    def get_state_display(self):
        """What the customer can do with it now; needs ``with_left()``."""
        if self.is_revoked:
            return _("Taken back: the review is hidden or deleted")
        if not self.left:
            return _("Used")
        day = date_format(timezone.localtime(self.expires_at), "d.m.Y H:i")
        text = _("Valid until %(date)s") if self.expires_at > timezone.now() else _("Expired on %(date)s")
        return text % {"date": day}


class BonusUse(models.Model):
    """A part of a bonus that paid for an order; it counts until the order is cancelled."""

    bonus = models.ForeignKey(Bonus, related_name="uses", on_delete=models.CASCADE)
    order = models.ForeignKey("Order", verbose_name=_("Order"), related_name="bonus_uses", on_delete=models.CASCADE)
    amount = models.DecimalField(_("Amount, UAH"), max_digits=10, decimal_places=2)

    class Meta:
        verbose_name = _("Used bonus")
        verbose_name_plural = _("Used bonuses")
        constraints = [
            models.UniqueConstraint(fields=["bonus", "order"], name="bonus_use_once_per_order"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="bonus_use_amount_positive"),
        ]

    def __str__(self):
        return f"{self.order_id}: {self.amount}"


class LoyaltyTier(models.Model):
    """Customers who have bought books for ``min_total`` get ``percent`` off. See ``catalog.loyalty``."""

    min_total = models.DecimalField(
        _("Bought in total, UAH"), max_digits=10, decimal_places=2, unique=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    percent = models.PositiveSmallIntegerField(
        _("Discount, %"), validators=[MinValueValidator(1), MaxValueValidator(90)],
    )

    class Meta:
        ordering = ["min_total"]
        verbose_name = _("Loyalty discount tier")
        verbose_name_plural = _("Loyalty discount tiers")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(percent__gte=1, percent__lte=90), name="loyalty_percent_valid",
                violation_error_message=_("The discount must be between 1 and 90 percent."),
            ),
        ]

    def __str__(self):
        return f"{self.min_total} — {self.percent}%"


class DeliveryMethod(models.Model):
    name = models.CharField(_("Name"), max_length=100, unique=True)
    name_en = models.CharField(_("Name in English"), max_length=100, blank=True)
    description = models.CharField(_("Description"), max_length=255, blank=True)
    description_en = models.CharField(_("Description in English"), max_length=255, blank=True)
    price = models.DecimalField(
        _("Price, UAH"), max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal("0"))],
    )
    free_from = models.DecimalField(
        _("Free from, UAH"), max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        help_text=_("Cost of the books from which delivery is free. Empty: never free."),
    )
    needs_address = models.BooleanField(_("Needs an address"), default=True)
    is_active = models.BooleanField(_("Active"), default=True)
    position = models.PositiveSmallIntegerField(_("Position"), default=0)

    class Meta:
        ordering = ["position", "name"]
        verbose_name = _("Delivery method")
        verbose_name_plural = _("Delivery methods")
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="delivery_price_non_negative"),
        ]

    def __str__(self):
        return f"{local(self, 'name')} — {number_format(self.price, 2)} {_('UAH')}"

    def price_for(self, goods):
        return Decimal("0.00") if self.free_from is not None and goods >= self.free_from else self.price


class PromoCode(models.Model):
    """The rules are checked in ``catalog.pricing.find_promo``."""

    class Kind(models.TextChoices):
        PERCENT = "percent", _("Percent")
        FIXED = "fixed", _("Fixed amount, UAH")

    code = models.CharField(_("Code"), max_length=30, unique=True)
    kind = models.CharField(_("Discount type"), max_length=7, choices=Kind, default=Kind.PERCENT)
    value = models.DecimalField(
        _("Discount"), max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))],
    )
    min_total = models.DecimalField(
        _("Minimum order, UAH"), max_digits=10, decimal_places=2, default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0"))],
    )
    starts_at = models.DateTimeField(_("Valid from"), null=True, blank=True)
    ends_at = models.DateTimeField(_("Valid until"), null=True, blank=True)
    max_uses = models.PositiveIntegerField(_("Maximum number of uses"), null=True, blank=True)
    once_per_user = models.BooleanField(_("Once per customer"), default=True)
    is_active = models.BooleanField(_("Active"), default=True)

    class Meta:
        ordering = ["code"]
        verbose_name = _("Promo code")
        verbose_name_plural = _("Promo codes")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(value__gt=0) & (~models.Q(kind="percent") | models.Q(value__lte=100)),
                name="promo_value_valid",
                violation_error_message=_("A percentage must be between 0.01 and 100."),
            ),
            models.CheckConstraint(
                condition=models.Q(starts_at=None) | models.Q(ends_at=None)
                | models.Q(ends_at__gt=models.F("starts_at")),
                name="promo_period_valid",
                violation_error_message=_("The end of the period must be later than its start."),
            ),
        ]

    def __str__(self):
        return self.code

    @staticmethod
    def normalize(code):
        return code.strip().upper()

    def clean_fields(self, exclude=None):
        self.code = self.normalize(self.code)  # before uniqueness is checked
        super().clean_fields(exclude)

    def save(self, *args, **kwargs):
        self.code = self.normalize(self.code)
        super().save(*args, **kwargs)


class Order(models.Model):
    """Change ``status`` only through ``catalog.orders``: it keeps the history and the stock right."""

    class Status(models.TextChoices):
        NEW = "new", _("Awaiting payment")
        PAID = "paid", _("Paid")
        SHIPPED = "shipped", _("Shipped")
        DELIVERED = "delivered", _("Delivered")
        CANCELLED = "cancelled", _("Cancelled")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    email = models.EmailField(_("Email"))
    # E-mails about the order are sent in the language it was made in.
    language = models.CharField(max_length=10, default="uk", editable=False)
    status = models.CharField(
        _("Status"), max_length=10, choices=Status, default=Status.NEW, db_index=True, editable=False,
    )
    created_at = models.DateTimeField(_("Created"), auto_now_add=True)
    paid_at = models.DateTimeField(_("Paid"), null=True, blank=True)
    stripe_session_id = models.CharField(max_length=255, unique=True, null=True, editable=False)
    # Prices and the address are copied: later changes in the shop or the account do not affect the order.
    delivery_method = models.ForeignKey(
        DeliveryMethod, verbose_name=_("Delivery method"), related_name="orders",
        on_delete=models.PROTECT, null=True, blank=True,
    )
    delivery_price = models.DecimalField(_("Delivery, UAH"), max_digits=8, decimal_places=2, default=Decimal("0"))
    recipient = models.CharField(_("Recipient"), max_length=200, blank=True)
    phone = models.CharField(_("Phone"), max_length=25, blank=True)
    delivery_address = models.CharField(_("Address"), max_length=400, blank=True)
    tracking_number = models.CharField(_("Tracking number"), max_length=50, blank=True)
    promo_code = models.ForeignKey(
        PromoCode, verbose_name=_("Promo code"), related_name="orders",
        on_delete=models.PROTECT, null=True, blank=True,
    )
    # At most one of the promo code and the loyalty percent is set: the better one for the buyer.
    loyalty_percent = models.PositiveSmallIntegerField(_("Loyalty discount, %"), default=0)
    # Everything taken off the price of the books, the two amounts below included.
    discount = models.DecimalField(_("Discount, UAH"), max_digits=10, decimal_places=2, default=Decimal("0"))
    first_order_discount = models.DecimalField(
        _("First order discount, UAH"), max_digits=10, decimal_places=2, default=Decimal("0"),
    )
    bonus_used = models.DecimalField(_("Paid with bonuses, UAH"), max_digits=10, decimal_places=2, default=Decimal("0"))

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("Order")
        verbose_name_plural = _("Orders")
        permissions = [
            ("ship_order", "Can ship and deliver orders"),
            ("cancel_order", "Can cancel any order, also a paid one"),
            ("view_sales_report", "Can view the sales report"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(discount__gte=0, delivery_price__gte=0), name="order_amounts_non_negative",
            ),
        ]

    def __str__(self):
        return str(self.pk)

    @property
    def goods_total(self):
        return sum((item.total for item in self.items.all()), Decimal("0.00"))

    @property
    def base_discount(self):
        """The part given by the promo code or the loyalty percent."""
        return self.discount - self.first_order_discount - self.bonus_used

    @property
    def total(self):
        return self.goods_total - self.discount + self.delivery_price

    @property
    def has_ebooks(self):
        return any(item.electronic for item in self.items.all())

    @property
    def only_ebooks(self):
        """Nothing has to be delivered."""
        items = self.items.all()
        return bool(items) and all(item.electronic for item in items)


class OrderItem(models.Model):
    order = models.ForeignKey(Order, related_name="items", on_delete=models.CASCADE)
    book = models.ForeignKey(Book, on_delete=models.SET_NULL, null=True, blank=True)
    title = models.CharField(_("Book title"), max_length=255)
    title_en = models.CharField(_("Title in English"), max_length=255, blank=True)
    electronic = models.BooleanField(_("E-book"), default=False)
    # Copied from the book: the buyer keeps the file even if the book leaves the catalog.
    file_name = models.CharField(max_length=255, blank=True, editable=False)
    quantity = models.PositiveIntegerField(_("Quantity"))
    # The price on the day of the order, already reduced if the book was on sale.
    unit_price = models.DecimalField(_("Unit price, UAH"), max_digits=10, decimal_places=2)
    # This row's part of ``Order.discount``; 0 in orders made before the parts were stored.
    discount = models.DecimalField(_("Discount, UAH"), max_digits=10, decimal_places=2, default=Decimal("0"))

    class Meta:
        verbose_name = _("Order item")
        verbose_name_plural = _("Order items")
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="order_item_quantity_positive"),
            models.CheckConstraint(condition=models.Q(unit_price__gte=0), name="order_item_price_nonnegative"),
        ]

    @property
    def full_title(self):
        """The title in the visitor's language; e-books are marked."""
        title = local(self, "title")
        return f"{title} ({_('e-book')})" if self.electronic else title

    @property
    def ebook_file(self):
        """The present file of the book, e.g. a corrected one, or the one that was sold."""
        if self.book and self.book.ebook_file:
            return self.book.ebook_file
        return FieldFile(None, Book._meta.get_field("ebook_file"), self.file_name)

    @property
    def total(self):
        return self.unit_price * self.quantity


class OrderStatusHistory(models.Model):
    order = models.ForeignKey(Order, related_name="history", on_delete=models.CASCADE)
    status = models.CharField(_("Status"), max_length=10, choices=Order.Status)
    created_at = models.DateTimeField(_("Date"), default=timezone.now)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("Changed by"), related_name="+",
        on_delete=models.SET_NULL, null=True, blank=True,
    )
    note = models.CharField(_("Note"), max_length=255, blank=True)

    class Meta:
        ordering = ["created_at", "pk"]
        verbose_name = _("Status change")
        verbose_name_plural = _("Status history")

    def __str__(self):
        return self.get_status_display()


class ReturnRequest(models.Model):
    """A buyer returns books of a delivered order. Change ``status`` only through ``catalog.returns``."""

    class Status(models.TextChoices):
        REQUESTED = "requested", _("Under consideration")
        APPROVED = "approved", _("Approved, waiting for the books")
        REJECTED = "rejected", _("Rejected")
        CANCELLED = "cancelled", _("Cancelled by the buyer")
        RECEIVED = "received", _("Books received")

    class Reason(models.TextChoices):
        DAMAGED = "damaged", _("Damaged or misprinted book")
        WRONG = "wrong", _("Not the book I ordered")
        # Books of good quality are not taken back in Ukraine; these two are only found in old requests.
        CHANGED_MIND = "changed_mind", _("I changed my mind")
        OTHER = "other", _("Other reason")

    ACCEPTED_REASONS = [(reason.value, reason.label) for reason in (Reason.DAMAGED, Reason.WRONG)]

    order = models.ForeignKey(Order, verbose_name=_("Order"), related_name="returns", on_delete=models.PROTECT)
    status = models.CharField(
        _("Status"), max_length=10, choices=Status, default=Status.REQUESTED, db_index=True, editable=False,
    )
    reason = models.CharField(_("Reason"), max_length=12, choices=Reason)
    comment = models.TextField(_("Comment"), max_length=1000, blank=True)
    # Counted once, when the request is created.
    refund = models.DecimalField(_("To refund, UAH"), max_digits=10, decimal_places=2)
    answer = models.TextField(_("Answer of the shop"), max_length=1000, blank=True)
    created_at = models.DateTimeField(_("Created"), default=timezone.now)
    decided_at = models.DateTimeField(_("Decision"), null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )
    received_at = models.DateTimeField(_("Books received"), null=True, blank=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="+", on_delete=models.SET_NULL, null=True, blank=True,
    )

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = _("Return")
        verbose_name_plural = _("Returns")
        permissions = [
            ("decide_returnrequest", "Can approve and reject returns"),
            ("receive_returnrequest", "Can receive returned books"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["order"], condition=models.Q(status="requested"), name="one_open_return_per_order",
            ),
            models.CheckConstraint(condition=models.Q(refund__gte=0), name="return_refund_non_negative"),
        ]

    def __str__(self):
        return str(self.pk)

    @property
    def will_refund(self):
        """Whether ``refund`` is still promised to the buyer: nobody pays for a refused or a withdrawn request."""
        return self.status not in (self.Status.REJECTED, self.Status.CANCELLED)


class ReturnItem(models.Model):
    request = models.ForeignKey(ReturnRequest, related_name="items", on_delete=models.CASCADE)
    order_item = models.ForeignKey(
        OrderItem, verbose_name=_("Book"), related_name="returns", on_delete=models.PROTECT,
    )
    quantity = models.PositiveIntegerField(_("Quantity"))

    class Meta:
        verbose_name = _("Returned book")
        verbose_name_plural = _("Returned books")
        constraints = [
            models.UniqueConstraint(fields=["request", "order_item"], name="return_item_once"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="return_item_quantity_positive"),
        ]

    def __str__(self):
        return f"{local(self.order_item, 'title')} × {self.quantity}"


class Refund(models.Model):
    """Money on its way back to the buyer. Create and change it only through ``catalog.refunds``."""

    class Status(models.TextChoices):
        PENDING = "pending", _("Waiting to be sent")
        SENT = "sent", _("Sent to the bank")
        SUCCEEDED = "succeeded", _("Refunded")
        FAILED = "failed", _("Failed")

    order = models.ForeignKey(Order, verbose_name=_("Order"), related_name="refunds", on_delete=models.PROTECT)
    # Empty for a cancelled order.
    return_request = models.OneToOneField(
        ReturnRequest, verbose_name=_("Return"), related_name="payout", on_delete=models.PROTECT,
        null=True, blank=True,
    )
    amount = models.DecimalField(_("Amount, UAH"), max_digits=10, decimal_places=2)
    status = models.CharField(_("Status"), max_length=10, choices=Status, default=Status.PENDING, db_index=True)
    # Names one request to Stripe, so that repeating it does not pay twice.
    key = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)
    stripe_refund_id = models.CharField(_("Refund in Stripe"), max_length=255, unique=True, null=True, editable=False)
    error = models.CharField(_("Error"), max_length=500, blank=True)
    created_at = models.DateTimeField(_("Created"), auto_now_add=True)
    updated_at = models.DateTimeField(_("Updated"), auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = _("Refund")
        verbose_name_plural = _("Refunds")
        permissions = [("handle_refund", "Can retry failed refunds and mark them as made by hand")]
        constraints = [
            models.UniqueConstraint(
                fields=["order"], condition=models.Q(return_request=None), name="one_refund_per_cancelled_order",
            ),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="refund_amount_positive"),
        ]

    def __str__(self):
        return f"{self.amount} · {self.get_status_display()}"


class StockMovement(models.Model):
    """Every change of the stock: by an order, its cancellation or return, or by an editor."""

    class Reason(models.TextChoices):
        ORDER = "order", _("Order")
        CANCELLATION = "cancellation", _("Cancellation")
        MANUAL = "manual", _("Manual change")
        RETURN = "return", _("Return")
        AUCTION = "auction", _("Auction")

    book = models.ForeignKey(
        Book, verbose_name=_("Book"), related_name="stock_movements", on_delete=models.CASCADE,
    )
    order = models.ForeignKey(
        Order, verbose_name=_("Order"), related_name="stock_movements",
        on_delete=models.SET_NULL, null=True, blank=True,
    )
    change = models.IntegerField(_("Change"))
    reason = models.CharField(_("Reason"), max_length=12, choices=Reason)
    created_at = models.DateTimeField(_("Date"), default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = _("Stock movement")
        verbose_name_plural = _("Stock movements")

    def __str__(self):
        return f"{self.change:+}"


class Cart(models.Model):
    """Cart of a user, shared by the website and the API. Guests keep theirs in the session."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cart")
    order_id = models.UUIDField(null=True, editable=False)

    class Meta:
        verbose_name = _("Cart")
        verbose_name_plural = _("Carts")

    def __str__(self):
        return f"{self._meta.verbose_name} {self.user}"

    @property
    def total(self):
        return sum((item.total for item in self.items.all()), Decimal("0.00"))

    def touch(self):
        """Call after every change: a checkout form opened before it becomes outdated."""
        self.order_id = uuid.uuid4()
        self.save(update_fields=["order_id"])


class CartItem(models.Model):
    cart = models.ForeignKey(Cart, related_name="items", on_delete=models.CASCADE)
    book = models.ForeignKey(Book, related_name="+", on_delete=models.CASCADE)
    electronic = models.BooleanField(_("E-book"), default=False)
    quantity = models.PositiveIntegerField(_("Quantity"), default=1, validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["pk"]
        verbose_name = _("Cart item")
        verbose_name_plural = _("Cart items")
        constraints = [
            models.UniqueConstraint(fields=["cart", "book", "electronic"], name="cart_item_unique_edition"),
            models.CheckConstraint(
                condition=models.Q(electronic=False) | models.Q(quantity=1), name="cart_item_one_ebook",
            ),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="cart_item_quantity_positive"),
        ]

    def __str__(self):
        return f"{self.book} × {self.quantity}"

    @property
    def total(self):
        return self.book.edition(self.electronic).sale_price * self.quantity
