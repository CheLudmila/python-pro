import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class Category(models.Model):
    name = models.CharField("Назва", max_length=150)
    slug = models.SlugField("Slug", max_length=150, unique=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = "Категорія"
        verbose_name_plural = "Категорії"

    def __str__(self):
        return self.name


class Book(models.Model):
    title = models.CharField("Назва", max_length=255)
    author = models.CharField("Автор", max_length=255)
    price = models.DecimalField(
        "Ціна, грн", max_digits=10, decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    description = models.TextField("Опис", blank=True)
    stock = models.PositiveIntegerField("Залишок", default=0)
    category = models.ForeignKey(
        Category, verbose_name="Категорія", on_delete=models.PROTECT,
        related_name="books",
    )

    class Meta:
        ordering = ["title", "pk"]
        verbose_name = "Книга"
        verbose_name_plural = "Книги"
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="book_price_nonnegative"),
            models.CheckConstraint(condition=models.Q(stock__gte=0), name="book_stock_nonnegative"),
        ]

    def __str__(self):
        return f"{self.title} — {self.author}"


class Order(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    email = models.EmailField("Email")
    created_at = models.DateTimeField("Створено", auto_now_add=True)
    paid_at = models.DateTimeField("Оплачено", null=True, blank=True)
    stripe_session_id = models.CharField(max_length=255, unique=True, null=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Замовлення"
        verbose_name_plural = "Замовлення"

    def __str__(self):
        return str(self.pk)

    @property
    def total(self):
        return sum((item.total for item in self.items.all()), Decimal("0.00"))


class OrderItem(models.Model):
    order = models.ForeignKey(Order, related_name="items", on_delete=models.CASCADE)
    book = models.ForeignKey(Book, on_delete=models.SET_NULL, null=True, blank=True)
    title = models.CharField("Назва книги", max_length=255)
    quantity = models.PositiveIntegerField("Кількість")
    unit_price = models.DecimalField("Ціна за одиницю, грн", max_digits=10, decimal_places=2)

    class Meta:
        verbose_name = "Позиція замовлення"
        verbose_name_plural = "Позиції замовлення"
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="order_item_quantity_positive"),
            models.CheckConstraint(condition=models.Q(unit_price__gte=0), name="order_item_price_nonnegative"),
        ]

    @property
    def total(self):
        return self.unit_price * self.quantity
