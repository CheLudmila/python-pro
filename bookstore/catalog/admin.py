from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from .models import Book, Category, Order, OrderItem
from .queries import category_statistics


class BookInline(admin.TabularInline):
    model = Book
    fields = ("title", "author", "price", "stock")
    extra = 1
    show_change_link = True


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "book_count")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}
    inlines = (BookInline,)

    def get_queryset(self, request):
        return category_statistics()

    @admin.display(description=_("Number of books"), ordering="book_count")
    def book_count(self, obj):
        return obj.book_count


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "category", "price", "stock")
    list_filter = ("category", "author", "stock")
    search_fields = ("title", "author", "description")
    list_editable = ("price", "stock")
    list_select_related = ("category",)
    autocomplete_fields = ("category",)


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    fields = ("book", "title", "quantity", "unit_price")
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "email", "created_at", "paid_at", "total")
    list_filter = ("created_at", "paid_at")
    search_fields = ("id", "email", "stripe_session_id")
    readonly_fields = ("id", "user", "email", "created_at", "paid_at", "stripe_session_id", "total")
    inlines = (OrderItemInline,)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("items")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
