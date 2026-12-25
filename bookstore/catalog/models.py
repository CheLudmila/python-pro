import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .fields import ISBNField

MAX_COVER_SIZE = 2 * 1024 * 1024


def validate_publication_year(year):
    """Next year is allowed: publishers announce books in advance."""
    if year > timezone.localdate().year + 1:
        raise ValidationError(_("The publication year is too far in the future."), code="year_in_future")


def validate_cover_size(file):
    if file.size > MAX_COVER_SIZE:
        raise ValidationError(_("The cover must not be larger than 2 MB."), code="cover_too_large")


class Category(models.Model):
    name = models.CharField(_("Name"), max_length=150)
    slug = models.SlugField(_("Slug"), max_length=150, unique=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = _("Category")
        verbose_name_plural = _("Categories")

    def __str__(self):
        return self.name


class Author(models.Model):
    name = models.CharField(_("Full name"), max_length=255, db_index=True)
    bio = models.TextField(_("Biography"), blank=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = _("Author")
        verbose_name_plural = _("Authors")

    def __str__(self):
        return self.name


class Publisher(models.Model):
    name = models.CharField(_("Name"), max_length=255, unique=True)
    description = models.TextField(_("Description"), blank=True)
    website = models.URLField(_("Website"), blank=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = _("Publisher")
        verbose_name_plural = _("Publishers")

    def __str__(self):
        return self.name


class BookQuerySet(models.QuerySet):
    def with_related(self):
        """Load everything a book card or an API payload shows."""
        return self.select_related("category", "publisher").prefetch_related("authors")


class Book(models.Model):
    class Language(models.TextChoices):
        UKRAINIAN = "uk", _("Ukrainian")
        ENGLISH = "en", _("English")
        POLISH = "pl", _("Polish")
        GERMAN = "de", _("German")
        FRENCH = "fr", _("French")

    title = models.CharField(_("Title"), max_length=255)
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
    stock = models.PositiveIntegerField(_("Stock"), default=0)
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
        ]

    def __str__(self):
        return f"{self.title} — {self.author_names}" if self.author_names else self.title

    @property
    def author_names(self):
        """Comma-separated authors; uses ``prefetch_related("authors")`` when it was called."""
        return ", ".join(author.name for author in self.authors.all()) if self.pk else ""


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
    status = models.CharField(
        _("Status"), max_length=10, choices=Status, default=Status.NEW, db_index=True, editable=False,
    )
    created_at = models.DateTimeField(_("Created"), auto_now_add=True)
    paid_at = models.DateTimeField(_("Paid"), null=True, blank=True)
    stripe_session_id = models.CharField(max_length=255, unique=True, null=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("Order")
        verbose_name_plural = _("Orders")

    def __str__(self):
        return str(self.pk)

    @property
    def total(self):
        return sum((item.total for item in self.items.all()), Decimal("0.00"))


class OrderItem(models.Model):
    order = models.ForeignKey(Order, related_name="items", on_delete=models.CASCADE)
    book = models.ForeignKey(Book, on_delete=models.SET_NULL, null=True, blank=True)
    title = models.CharField(_("Book title"), max_length=255)
    quantity = models.PositiveIntegerField(_("Quantity"))
    unit_price = models.DecimalField(_("Unit price, UAH"), max_digits=10, decimal_places=2)

    class Meta:
        verbose_name = _("Order item")
        verbose_name_plural = _("Order items")
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="order_item_quantity_positive"),
            models.CheckConstraint(condition=models.Q(unit_price__gte=0), name="order_item_price_nonnegative"),
        ]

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


class StockMovement(models.Model):
    """Stock written off by an order (negative ``change``) or returned by its cancellation."""

    class Reason(models.TextChoices):
        ORDER = "order", _("Order")
        CANCELLATION = "cancellation", _("Cancellation")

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
    quantity = models.PositiveIntegerField(_("Quantity"), default=1, validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["pk"]
        verbose_name = _("Cart item")
        verbose_name_plural = _("Cart items")
        constraints = [
            models.UniqueConstraint(fields=["cart", "book"], name="cart_item_unique_book"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="cart_item_quantity_positive"),
        ]

    def __str__(self):
        return f"{self.book} × {self.quantity}"

    @property
    def total(self):
        return self.book.price * self.quantity
