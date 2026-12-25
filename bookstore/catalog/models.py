import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _


class Category(models.Model):
    name = models.CharField(_("Name"), max_length=150)
    slug = models.SlugField(_("Slug"), max_length=150, unique=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = _("Category")
        verbose_name_plural = _("Categories")

    def __str__(self):
        return self.name


class Book(models.Model):
    title = models.CharField(_("Title"), max_length=255)
    author = models.CharField(_("Author"), max_length=255)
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

    class Meta:
        ordering = ["title", "pk"]
        verbose_name = _("Book")
        verbose_name_plural = _("Books")
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="book_price_nonnegative"),
            models.CheckConstraint(condition=models.Q(stock__gte=0), name="book_stock_nonnegative"),
        ]

    def __str__(self):
        return f"{self.title} — {self.author}"


class Order(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    email = models.EmailField(_("Email"))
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


class Cart(models.Model):
    """Cart of an API user. The website keeps its own cart in the session (``catalog.cart``)."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cart")

    class Meta:
        verbose_name = _("Cart")
        verbose_name_plural = _("Carts")

    def __str__(self):
        return f"{self._meta.verbose_name} {self.user}"

    @property
    def total(self):
        return sum((item.total for item in self.items.all()), Decimal("0.00"))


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
