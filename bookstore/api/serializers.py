from django.db import models
from django.utils.translation import gettext as _
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.reverse import reverse

from accounts.models import EMAIL_TAKEN, Address, User
from catalog.ebooks import PAID, check_ebook
from catalog.fields import normalize_isbn
from catalog.models import (
    EBOOK_INCOMPLETE, Author, Bonus, Book, Cart, CartItem, Category, DeliveryMethod, LoyaltyTier, Order, OrderItem,
    News, Offer, OrderStatusHistory, PromoCode, Promotion, Publisher, Refund, ReturnItem, ReturnRequest, Review,
    StockAlert, WishlistItem,
)

from catalog.stock_alerts import AlertError, subscribe


class ProfileSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(max_length=254, required=False)
    current_password = serializers.CharField(write_only=True, required=False, trim_whitespace=False)

    class Meta:
        model = User
        fields = ("username", "first_name", "last_name", "birth_date", "email", "current_password")
        read_only_fields = ("username",)

    def validate_email(self, email):
        if User.email_taken(email, exclude_pk=self.instance.pk):
            raise serializers.ValidationError(EMAIL_TAKEN, code="unique")
        return email

    def validate_birth_date(self, value):
        if self.instance.birth_date and value != self.instance.birth_date:
            raise serializers.ValidationError(_("Only the shop can change it."))
        return value

    def validate(self, data):
        password = data.pop("current_password", "")
        if data.get("email", self.instance.email) != self.instance.email:
            if not self.instance.check_password(password):
                raise serializers.ValidationError(
                    {"current_password": [_("Enter your current password to change the email address.")]},
                )
        return data


class AddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = Address
        fields = ("id", "recipient", "phone", "city", "street", "postal_code", "is_default")


class CategoryBriefSerializer(serializers.ModelSerializer):
    """Category as it is nested into a book."""

    class Meta:
        model = Category
        fields = ("id", "name", "name_en", "slug")


class BookCountSerializer(serializers.ModelSerializer):
    book_count = serializers.SerializerMethodField()

    @extend_schema_field(int)
    def get_book_count(self, obj):
        # The annotation is missing only right after creation, when there are no books yet.
        return getattr(obj, "book_count", 0)


class CategorySerializer(BookCountSerializer):
    class Meta:
        model = Category
        fields = ("id", "name", "name_en", "slug", "book_count")


class AuthorSerializer(BookCountSerializer):
    class Meta:
        model = Author
        fields = ("id", "name", "name_en", "bio", "bio_en", "book_count")


class PublisherSerializer(BookCountSerializer):
    class Meta:
        model = Publisher
        fields = ("id", "name", "name_en", "description", "description_en", "website", "book_count")


class AuthorBriefSerializer(serializers.ModelSerializer):
    """Author as it is nested into a book."""

    class Meta:
        model = Author
        fields = ("id", "name", "name_en")


class PublisherBriefSerializer(serializers.ModelSerializer):
    """Publisher as it is nested into a book."""

    class Meta:
        model = Publisher
        fields = ("id", "name", "name_en")


class ISBNSerializerField(serializers.CharField):
    """Normalizes before the validators run, so uniqueness is checked on the stored form."""

    def to_internal_value(self, data):
        return normalize_isbn(super().to_internal_value(data))


class BookSerializer(serializers.ModelSerializer):
    """Reads return nested objects, writes take ``category_id``, ``publisher_id`` and ``author_ids``."""

    author = serializers.CharField(source="author_names", read_only=True, help_text="All authors as text.")
    average_rating = serializers.FloatField(read_only=True, default=None, allow_null=True)
    review_count = serializers.IntegerField(read_only=True, default=0)
    sale_percent = serializers.IntegerField(read_only=True, help_text="0 when the book is not on sale.")
    sale_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, read_only=True, help_text="What the book costs now.",
    )
    ebook_sale_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, read_only=True, allow_null=True,
        help_text="What the e-book costs now; null if there is none.",
    )
    authors = AuthorBriefSerializer(many=True, read_only=True)
    author_ids = serializers.PrimaryKeyRelatedField(
        queryset=Author.objects.all(), source="authors", many=True, allow_empty=False, write_only=True,
    )
    publisher = PublisherBriefSerializer(read_only=True)
    publisher_id = serializers.PrimaryKeyRelatedField(
        queryset=Publisher.objects.all(), source="publisher", write_only=True, required=False, allow_null=True,
    )
    category = CategoryBriefSerializer(read_only=True)
    category_id = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.all(), source="category", write_only=True,
    )

    class Meta:
        model = Book
        fields = (
            "id", "title", "title_en", "author", "authors", "author_ids", "publisher", "publisher_id", "isbn", "year",
            "language", "pages", "cover", "price", "description", "description_en", "stock", "category", "category_id",
            "average_rating", "review_count", "sale_percent", "sale_price", "ebook_price", "ebook_sale_price",
            "ebook_file",
        )
        extra_kwargs = {"ebook_file": {"write_only": True}}

    def build_standard_field(self, field_name, model_field):
        field_class, kwargs = super().build_standard_field(field_name, model_field)
        return (ISBNSerializerField if field_name == "isbn" else field_class), kwargs

    def validate_isbn(self, value):
        return value or None  # an empty string would break uniqueness

    def validate(self, data):
        price, file = (
            data.get(name, getattr(self.instance, name, None)) for name in ("ebook_price", "ebook_file")
        )
        if (price is None) != (not file):
            raise serializers.ValidationError({"ebook_price": [EBOOK_INCOMPLETE]})
        return data


class BookBriefSerializer(serializers.ModelSerializer):
    """Book as it is nested into a cart item."""

    author = serializers.CharField(source="author_names", read_only=True)
    sale_percent = serializers.IntegerField(read_only=True, help_text="0 when the book is not on sale.")
    sale_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, read_only=True, help_text="What the book costs now.",
    )

    ebook_sale_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, read_only=True, allow_null=True,
        help_text="What the e-book costs now; null if there is none.",
    )

    class Meta:
        model = Book
        fields = (
            "id", "title", "title_en", "author", "price", "sale_percent", "sale_price", "stock", "ebook_price",
            "ebook_sale_price",
        )


class ReviewSerializer(serializers.ModelSerializer):
    book = serializers.PrimaryKeyRelatedField(queryset=Book.objects.all())
    author = serializers.CharField(source="author_name", read_only=True)

    class Meta:
        model = Review
        fields = ("id", "book", "author", "rating", "text", "is_visible", "created_at")
        read_only_fields = ("is_visible",)

    def validate_book(self, book):
        if self.instance:
            if book != self.instance.book:
                raise serializers.ValidationError(_("A review cannot be moved to another book."))
            return book
        user = self.context["request"].user
        if not Review.allowed(user, book):
            raise serializers.ValidationError(_("You can review a book after you have received it."))
        if Review.objects.filter(book=book, user=user).exists():
            raise serializers.ValidationError(_("You have already reviewed this book."), code="unique")
        return book


class WishlistItemSerializer(serializers.ModelSerializer):
    book = BookBriefSerializer(read_only=True)
    book_id = serializers.PrimaryKeyRelatedField(queryset=Book.objects.all(), source="book", write_only=True)

    class Meta:
        model = WishlistItem
        fields = ("id", "book", "book_id", "created_at")

    def create(self, validated_data):
        return WishlistItem.objects.get_or_create(**validated_data)[0]


class StockAlertSerializer(serializers.ModelSerializer):
    book = BookBriefSerializer(read_only=True)
    book_id = serializers.PrimaryKeyRelatedField(queryset=Book.objects.all(), source="book", write_only=True)

    class Meta:
        model = StockAlert
        fields = ("id", "book", "book_id", "created_at")

    def create(self, validated_data):
        try:
            return subscribe(**validated_data)
        except AlertError as error:
            raise serializers.ValidationError({"book_id": [str(error)]}) from error


def _check_stock(book, quantity):
    if quantity > book.stock:
        raise serializers.ValidationError({"quantity": [_("Not enough copies in stock.")]})


def _check_single(quantity):
    if quantity != 1:
        raise serializers.ValidationError({"quantity": [_("One copy of an e-book is enough.")]})


class CartItemSerializer(serializers.ModelSerializer):
    book = BookBriefSerializer(read_only=True)
    book_id = serializers.PrimaryKeyRelatedField(
        queryset=Book.objects.all(), source="book", write_only=True,
    )
    total = serializers.DecimalField(max_digits=20, decimal_places=2, read_only=True)

    class Meta:
        model = CartItem
        fields = ("id", "book", "book_id", "electronic", "quantity", "total")

    def create(self, validated_data):
        """Add a book; adding one that is already in the cart increases its quantity. An e-book is always one copy."""
        cart, book, quantity = validated_data["cart"], validated_data["book"], validated_data.get("quantity", 1)
        edition = {"book": book, "electronic": validated_data.get("electronic", False)}
        item = cart.items.filter(**edition).first() or CartItem(cart=cart, quantity=0, **edition)
        if item.electronic:
            try:
                check_ebook(cart.user, book)
            except ValueError as error:
                raise serializers.ValidationError({"book_id": [str(error)]}) from error
            _check_single(quantity)
            item.quantity = 1
        else:
            item.quantity += quantity
            _check_stock(book, item.quantity)
        item.save()
        return item


class CartItemUpdateSerializer(CartItemSerializer):
    """Only the quantity of an existing item can be changed."""

    class Meta(CartItemSerializer.Meta):
        fields = ("id", "book", "electronic", "quantity", "total")
        read_only_fields = ("electronic",)

    book_id = None

    def validate_quantity(self, quantity):
        if self.instance.electronic:
            if quantity != 1:
                raise serializers.ValidationError(_("One copy of an e-book is enough."))
        elif quantity > self.instance.book.stock:
            raise serializers.ValidationError(_("Not enough copies in stock."))
        return quantity


class CartSerializer(serializers.ModelSerializer):
    items = CartItemSerializer(many=True, read_only=True)
    total = serializers.DecimalField(max_digits=20, decimal_places=2, read_only=True)

    class Meta:
        model = Cart
        fields = ("items", "total")


class OrderItemSerializer(serializers.ModelSerializer):
    total = serializers.DecimalField(max_digits=20, decimal_places=2, read_only=True)

    download = serializers.SerializerMethodField(help_text="Where the buyer gets the paid e-book; otherwise null.")

    class Meta:
        model = OrderItem
        fields = (
            "id", "book", "title", "title_en", "electronic", "quantity", "unit_price", "discount", "total", "download",
        )

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_download(self, item):
        order, request = item.order, self.context.get("request")
        if not item.electronic or order.status not in PAID or request is None or order.user_id != request.user.pk:
            return None
        return reverse("api:order-ebook", args=[order.pk, item.pk], request=request)


class OrderStatusHistorySerializer(serializers.ModelSerializer):
    note = serializers.SerializerMethodField()

    class Meta:
        model = OrderStatusHistory
        fields = ("status", "created_at", "note")

    @extend_schema_field(str)
    def get_note(self, entry):
        return _(entry.note) if entry.note else ""


class FormBooleanField(serializers.BooleanField):
    """A flag missing from form data keeps the model default; DRF would read it as an unticked checkbox."""

    default_empty_html = serializers.empty


class DefaultsSerializer(serializers.ModelSerializer):
    serializer_field_mapping = {
        **serializers.ModelSerializer.serializer_field_mapping, models.BooleanField: FormBooleanField,
    }


class DeliveryMethodSerializer(DefaultsSerializer):
    class Meta:
        model = DeliveryMethod
        fields = (
            "id", "name", "name_en", "description", "description_en", "price", "free_from", "needs_address",
            "is_active", "position",
        )


class PromotionSerializer(DefaultsSerializer):
    class Meta:
        model = Promotion
        fields = ("id", "name", "name_en", "percent", "books", "categories", "starts_at", "ends_at", "is_active")

    def validate(self, data):
        return _check_period(self, data)


class NewsSerializer(DefaultsSerializer):
    closed = serializers.BooleanField(
        read_only=True, default=False, help_text="Whether the current user has closed it; false for guests.",
    )

    class Meta:
        model = News
        fields = ("id", "title", "title_en", "text", "text_en", "starts_at", "ends_at", "is_active", "closed")

    def validate(self, data):
        return _check_period(self, data)


class OfferSerializer(DefaultsSerializer):
    percent = serializers.IntegerField(
        source="promotion.percent", read_only=True, default=None, help_text="Discount of the promotion.",
    )

    class Meta:
        model = Offer
        fields = (
            "id", "title", "title_en", "slug", "text", "text_en", "image", "promotion", "percent", "starts_at",
            "ends_at", "is_active",
        )

    def validate(self, data):
        return _check_period(self, data)


class LoyaltyTierSerializer(serializers.ModelSerializer):
    class Meta:
        model = LoyaltyTier
        fields = ("min_total", "percent")


class LoyaltySerializer(serializers.Serializer):
    spent = serializers.DecimalField(max_digits=20, decimal_places=2)
    percent = serializers.IntegerField()
    left = serializers.DecimalField(
        max_digits=20, decimal_places=2, allow_null=True, help_text="Missing to the next tier; null on the last one",
    )
    next_tier = LoyaltyTierSerializer(allow_null=True)


def _check_period(serializer, data):
    starts_at, ends_at = (
        data.get(name, getattr(serializer.instance, name, None)) for name in ("starts_at", "ends_at")
    )
    if starts_at and ends_at and ends_at <= starts_at:
        raise serializers.ValidationError({"ends_at": [_("The end of the period must be later than its start.")]})
    return data


class PromoCodeSerializer(DefaultsSerializer):
    class Meta:
        model = PromoCode
        fields = (
            "id", "code", "kind", "value", "min_total", "starts_at", "ends_at", "max_uses", "once_per_user",
            "is_active",
        )

    def validate_code(self, code):
        code = PromoCode.normalize(code)
        if PromoCode.objects.filter(code=code).exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError(_("This promo code already exists."), code="unique")
        return code

    def validate(self, data):
        def value(name):
            return data.get(name, getattr(self.instance, name, None))

        if (value("kind") or PromoCode.Kind.PERCENT) == PromoCode.Kind.PERCENT and value("value") > 100:
            raise serializers.ValidationError({"value": [_("A percentage must be between 0.01 and 100.")]})
        return _check_period(self, data)


class OwnAddressField(serializers.PrimaryKeyRelatedField):
    def get_queryset(self):
        return Address.objects.filter(user_id=self.context["request"].user.pk)


class BonusSerializer(serializers.ModelSerializer):
    left = serializers.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        model = Bonus
        fields = ("id", "kind", "book", "amount", "left", "created_at", "expires_at", "is_revoked")


class RecommendationsSerializer(serializers.Serializer):
    bought_together = BookSerializer(many=True, help_text="Often in the same orders; the most popular first.")
    similar = BookSerializer(many=True, help_text="By the same authors or of the same category.")


class BonusesSerializer(serializers.Serializer):
    balance = serializers.DecimalField(max_digits=10, decimal_places=2, help_text="What can be spent now.")
    first_order_percent = serializers.IntegerField(help_text="0 if the customer already has an order.")
    bonuses = BonusSerializer(many=True)


class CheckoutChoicesSerializer(serializers.Serializer):
    delivery_method = serializers.PrimaryKeyRelatedField(
        queryset=DeliveryMethod.objects.filter(is_active=True), required=False, allow_null=True,
    )
    address = OwnAddressField(queryset=Address.objects.none(), required=False, allow_null=True)
    promo_code = serializers.CharField(max_length=30, required=False, allow_blank=True)
    use_bonuses = serializers.BooleanField(required=False, help_text="Pay for a part of the books with bonuses.")


class OrderCreateSerializer(CheckoutChoicesSerializer):
    """The items come from the cart. The profile email is used if ``email`` is not sent."""

    email = serializers.EmailField(required=False)


class QuoteSerializer(serializers.Serializer):
    goods = serializers.DecimalField(max_digits=20, decimal_places=2)
    discount = serializers.DecimalField(
        max_digits=20, decimal_places=2, help_text="All discounts and bonuses together.",
    )
    first_order_discount = serializers.DecimalField(max_digits=20, decimal_places=2)
    bonus_used = serializers.DecimalField(max_digits=20, decimal_places=2)
    promo_code = serializers.CharField(
        source="promo.code", default=None, help_text="null if the promo code was not better than the other discounts",
    )
    loyalty_percent = serializers.IntegerField()
    delivery = serializers.DecimalField(max_digits=20, decimal_places=2)
    total = serializers.DecimalField(max_digits=20, decimal_places=2)


class DemoPaymentSerializer(serializers.Serializer):
    card_number = serializers.CharField(max_length=25, help_text="4242424242424242 is accepted")
    expiry = serializers.CharField(max_length=5, help_text="MM/YY")
    cvc = serializers.CharField(max_length=3)


class ShipSerializer(serializers.Serializer):
    tracking_number = serializers.CharField(max_length=50, required=False, allow_blank=True)


class RefundSerializer(serializers.ModelSerializer):
    error = serializers.SerializerMethodField(help_text="Why it has failed; only for employees.")

    class Meta:
        model = Refund
        fields = ("id", "order", "return_request", "amount", "status", "error", "created_at", "updated_at")
        read_only_fields = fields

    def get_error(self, refund) -> str:
        return refund.error if self.context["request"].user.has_perm("catalog.view_refund") else ""


class OrderSerializer(serializers.ModelSerializer):
    """After an order is created, ``email`` is the only field its owner can change."""

    user = serializers.CharField(source="user.username", read_only=True)
    items = OrderItemSerializer(many=True, read_only=True)
    history = OrderStatusHistorySerializer(many=True, read_only=True)
    refunds = RefundSerializer(many=True, read_only=True)
    delivery_method = serializers.CharField(source="delivery_method.name", read_only=True, default=None)
    promo_code = serializers.CharField(source="promo_code.code", read_only=True, default=None)
    goods_total = serializers.DecimalField(max_digits=20, decimal_places=2, read_only=True)
    total = serializers.DecimalField(max_digits=20, decimal_places=2, read_only=True)

    class Meta:
        model = Order
        fields = (
            "id", "user", "email", "status", "created_at", "paid_at", "items", "goods_total", "promo_code",
            "loyalty_percent", "discount", "first_order_discount", "bonus_used", "delivery_method",
            "delivery_price", "recipient", "phone",
            "delivery_address",
            "tracking_number", "total", "history", "refunds",
        )
        read_only_fields = [name for name in fields if name != "email"]


class ReturnItemSerializer(serializers.ModelSerializer):
    title = serializers.CharField(source="order_item.title", read_only=True)

    class Meta:
        model = ReturnItem
        fields = ("order_item", "title", "quantity")


class ReturnSerializer(serializers.ModelSerializer):
    user = serializers.CharField(source="order.user.username", read_only=True)
    items = ReturnItemSerializer(many=True)
    refund_status = serializers.ChoiceField(
        source="payout.status", choices=Refund.Status, default=None, allow_null=True, read_only=True,
        help_text="null until the books are received or if there is nothing to refund",
    )

    class Meta:
        model = ReturnRequest
        fields = (
            "id", "order", "user", "status", "reason", "comment", "items", "refund", "refund_status", "answer",
            "created_at", "decided_at", "received_at",
        )
        read_only_fields = fields


class ReturnItemCreateSerializer(serializers.Serializer):
    order_item = serializers.IntegerField(help_text="``id`` from the ``items`` of the order")
    quantity = serializers.IntegerField(min_value=1)


class OwnOrderField(serializers.PrimaryKeyRelatedField):
    def get_queryset(self):
        return Order.objects.filter(user_id=self.context["request"].user.pk)


class ReturnCreateSerializer(serializers.Serializer):
    order = OwnOrderField(queryset=Order.objects.none(), pk_field=serializers.UUIDField())
    items = ReturnItemCreateSerializer(many=True, allow_empty=False)
    reason = serializers.ChoiceField(choices=ReturnRequest.ACCEPTED_REASONS)
    comment = serializers.CharField(max_length=1000, required=False, allow_blank=True)

    def validate_items(self, items):
        if len({row["order_item"] for row in items}) < len(items):
            raise serializers.ValidationError(_("The same book is listed twice."))
        return items


class ReturnAnswerSerializer(serializers.Serializer):
    answer = serializers.CharField(max_length=1000, required=False, allow_blank=True)


class MoneyField(serializers.DecimalField):
    def __init__(self, **kwargs):
        super().__init__(max_digits=20, decimal_places=2, **kwargs)


class SalesDaySerializer(serializers.Serializer):
    date = serializers.DateField()
    orders = serializers.IntegerField()
    revenue = MoneyField()


class SoldBookSerializer(serializers.Serializer):
    title = serializers.CharField()
    quantity = serializers.IntegerField()
    amount = MoneyField()


class SalesReportSerializer(serializers.Serializer):
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    orders = serializers.IntegerField()
    goods = MoneyField()
    discount = MoneyField()
    delivery = MoneyField()
    revenue = MoneyField()
    refunds = MoneyField()
    net_revenue = MoneyField()
    average_order = MoneyField()
    days = SalesDaySerializer(many=True)
    top_books = SoldBookSerializer(many=True)
