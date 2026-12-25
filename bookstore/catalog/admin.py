from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from .models import Author, Book, Category, Order, OrderItem, Publisher
from .queries import authors_with_book_count, category_statistics, publishers_with_book_count


class BookInline(admin.TabularInline):
    model = Book
    fields = ("title", "authors", "price", "stock")
    autocomplete_fields = ("authors",)
    extra = 1
    show_change_link = True

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("authors")


class BookCountMixin:
    @admin.display(description=_("Number of books"), ordering="book_count")
    def book_count(self, obj):
        return obj.book_count


@admin.register(Category)
class CategoryAdmin(BookCountMixin, admin.ModelAdmin):
    list_display = ("name", "slug", "book_count")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}
    inlines = (BookInline,)

    def get_queryset(self, request):
        return category_statistics()


@admin.register(Author)
class AuthorAdmin(BookCountMixin, admin.ModelAdmin):
    list_display = ("name", "book_count")
    search_fields = ("name",)

    def get_queryset(self, request):
        return authors_with_book_count()

    def get_deleted_objects(self, objs, request):
        """An author with books stays, otherwise the books would silently lose the author."""
        deleted, counts, missing_permissions, protected = super().get_deleted_objects(objs, request)
        protected = [*protected, *(str(author) for author in objs if author.books.exists())]
        return deleted, counts, missing_permissions, protected


@admin.register(Publisher)
class PublisherAdmin(BookCountMixin, admin.ModelAdmin):
    list_display = ("name", "website", "book_count")
    search_fields = ("name",)

    def get_queryset(self, request):
        return publishers_with_book_count()


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    list_display = ("title", "author_names", "category", "publisher", "price", "stock")
    list_filter = ("category", "language", "publisher", "authors", "stock")
    search_fields = ("title", "authors__name", "description", "isbn")
    list_editable = ("price", "stock")
    autocomplete_fields = ("category", "authors", "publisher")

    def get_queryset(self, request):
        return super().get_queryset(request).with_related()

    @admin.display(description=_("Authors"))
    def author_names(self, obj):
        return obj.author_names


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
