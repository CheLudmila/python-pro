from django.utils.translation import gettext as _
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from catalog.models import Book, Cart, CartItem, Category, Order, OrderItem


class CategoryBriefSerializer(serializers.ModelSerializer):
    """Category as it is nested into a book."""

    class Meta:
        model = Category
        fields = ("id", "name", "slug")


class CategorySerializer(serializers.ModelSerializer):
    book_count = serializers.SerializerMethodField()

    class Meta:
        model = Category
        fields = ("id", "name", "slug", "book_count")

    @extend_schema_field(int)
    def get_book_count(self, category):
        # The annotation is missing only right after creation, when there are no books yet.
        return getattr(category, "book_count", 0)


class BookSerializer(serializers.ModelSerializer):
    """Reads return the nested category, writes take ``category_id``."""

    category = CategoryBriefSerializer(read_only=True)
    category_id = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.all(), source="category", write_only=True,
    )

    class Meta:
        model = Book
        fields = ("id", "title", "author", "price", "description", "stock", "category", "category_id")


class BookBriefSerializer(serializers.ModelSerializer):
    """Book as it is nested into a cart item."""

    class Meta:
        model = Book
        fields = ("id", "title", "author", "price", "stock")


def _check_stock(book, quantity):
    if quantity > book.stock:
        raise serializers.ValidationError({"quantity": [_("Not enough copies in stock.")]})


class CartItemSerializer(serializers.ModelSerializer):
    book = BookBriefSerializer(read_only=True)
    book_id = serializers.PrimaryKeyRelatedField(
        queryset=Book.objects.all(), source="book", write_only=True,
    )
    total = serializers.DecimalField(max_digits=20, decimal_places=2, read_only=True)

    class Meta:
        model = CartItem
        fields = ("id", "book", "book_id", "quantity", "total")

    def create(self, validated_data):
        """Add a book; adding one that is already in the cart increases its quantity."""
        cart, book = validated_data["cart"], validated_data["book"]
        item = cart.items.filter(book=book).first() or CartItem(cart=cart, book=book, quantity=0)
        item.quantity += validated_data.get("quantity", 1)
        _check_stock(book, item.quantity)
        item.save()
        return item


class CartItemUpdateSerializer(CartItemSerializer):
    """Only the quantity of an existing item can be changed."""

    class Meta(CartItemSerializer.Meta):
        fields = ("id", "book", "quantity", "total")

    book_id = None

    def validate_quantity(self, quantity):
        if quantity > self.instance.book.stock:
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

    class Meta:
        model = OrderItem
        fields = ("id", "book", "title", "quantity", "unit_price", "total")


class OrderSerializer(serializers.ModelSerializer):
    """Items are copied from the cart, so ``email`` is the only field a client can write."""

    user = serializers.CharField(source="user.username", read_only=True)
    items = OrderItemSerializer(many=True, read_only=True)
    total = serializers.DecimalField(max_digits=20, decimal_places=2, read_only=True)

    class Meta:
        model = Order
        fields = ("id", "user", "email", "created_at", "paid_at", "items", "total")
        read_only_fields = ("paid_at",)
        extra_kwargs = {"email": {"required": False}}
