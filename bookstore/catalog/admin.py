from django.contrib import admin, messages
from django.db.models import Count, Q
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from .forms import BookAdminForm
from .models import (
    Author, Bonus, BonusUse, Book, Category, DeliveryMethod, LoyaltyTier, News, Offer, Order, OrderItem,
    OrderStatusHistory, PromoCode,
    Promotion, Publisher, Refund, ReturnItem, ReturnRequest, Review, StockMovement,
)
from .orders import OrderError, cancel_order, change_status
from .queries import authors_with_book_count, category_statistics, publishers_with_book_count
from .refunds import RefundError, describe, mark_refunded, retry_refund


class BookInline(admin.TabularInline):
    model = Book
    form = BookAdminForm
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
    search_fields = ("name", "name_en", "slug")
    prepopulated_fields = {"slug": ("name",)}
    inlines = (BookInline,)

    def get_queryset(self, request):
        return category_statistics()


@admin.register(Author)
class AuthorAdmin(BookCountMixin, admin.ModelAdmin):
    list_display = ("name", "book_count")
    search_fields = ("name", "name_en")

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
    search_fields = ("name", "name_en")

    def get_queryset(self, request):
        return publishers_with_book_count()


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    form = BookAdminForm
    list_display = ("title", "author_names", "category", "publisher", "price", "stock")
    list_filter = ("category", "language", "publisher", "authors", "stock")
    search_fields = ("title", "title_en", "authors__name", "authors__name_en", "description", "isbn")
    list_editable = ("price", "stock")
    autocomplete_fields = ("category", "authors", "publisher")

    def get_queryset(self, request):
        return super().get_queryset(request).with_related()

    def get_changelist_form(self, request, **kwargs):
        return super().get_changelist_form(request, **{"form": BookAdminForm, **kwargs})

    @admin.display(description=_("Authors"))
    def author_names(self, obj):
        return obj.local_author_names


class ReadOnlyInline(admin.TabularInline):
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class OrderItemInline(ReadOnlyInline):
    model = OrderItem
    fields = ("book", "title", "electronic", "quantity", "unit_price")


class OrderHistoryInline(ReadOnlyInline):
    model = OrderStatusHistory
    fields = ("created_at", "status", "user", "note")


class RefundInline(ReadOnlyInline):
    model = Refund
    fields = readonly_fields = ("created_at", "return_request", "amount", "status", "error")


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "email", "status", "created_at", "paid_at", "total")
    list_filter = ("status", "created_at", "paid_at")
    search_fields = ("id", "email", "stripe_session_id")
    readonly_fields = (
        "id", "user", "email", "status", "created_at", "paid_at", "stripe_session_id", "delivery_method",
        "delivery_price", "recipient", "phone", "delivery_address", "promo_code", "loyalty_percent",
        "discount", "first_order_discount", "bonus_used", "total",
    )
    inlines = (OrderItemInline, RefundInline, OrderHistoryInline)
    actions = ("mark_shipped", "mark_delivered", "cancel_orders")

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("items")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_ship_permission(self, request):
        return request.user.has_perm("catalog.ship_order")

    def has_cancel_permission(self, request):
        return request.user.has_perm("catalog.cancel_order")

    def _apply(self, request, orders, change):
        """Run ``change`` for every selected order and report failures one by one."""
        done = 0
        for order in orders:
            try:
                change(order)
                done += 1
            except OrderError as error:
                self.message_user(request, f"{order.pk}: {error}", messages.ERROR)
        if done:
            self.message_user(request, gettext("Orders updated: %(count)s.") % {"count": done})

    @admin.action(description=_("Mark as shipped"), permissions=["ship"])
    def mark_shipped(self, request, queryset):
        self._apply(request, queryset, lambda order: change_status(order, Order.Status.SHIPPED, request.user))

    @admin.action(description=_("Mark as delivered"), permissions=["ship"])
    def mark_delivered(self, request, queryset):
        self._apply(request, queryset, lambda order: change_status(order, Order.Status.DELIVERED, request.user))

    @admin.action(description=_("Cancel and return the books to the stock"), permissions=["cancel"])
    def cancel_orders(self, request, queryset):
        def cancel(order):
            cancel_order(order, user=request.user, allow_paid=True)
            for refund in order.refunds.all():
                failed = refund.status == Refund.Status.FAILED
                self.message_user(
                    request, f"{order.pk}: {describe(refund)}", messages.WARNING if failed else messages.INFO,
                )

        self._apply(request, queryset, cancel)


@admin.register(DeliveryMethod)
class DeliveryMethodAdmin(admin.ModelAdmin):
    list_display = ("name", "price", "free_from", "needs_address", "is_active", "position")
    list_editable = ("price", "is_active", "position")


@admin.register(Promotion)
class PromotionAdmin(admin.ModelAdmin):
    list_display = ("name", "percent", "starts_at", "ends_at", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "name_en")
    autocomplete_fields = ("books", "categories")


@admin.register(News)
class NewsAdmin(admin.ModelAdmin):
    list_display = ("title", "starts_at", "ends_at", "is_active", "closed_count")
    list_filter = ("is_active",)
    search_fields = ("title", "title_en", "text")

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(closed_count=Count("closed_by"))

    @admin.display(description=_("Closed by customers"), ordering="closed_count")
    def closed_count(self, obj):
        return obj.closed_count


@admin.register(Offer)
class OfferAdmin(admin.ModelAdmin):
    list_display = ("title", "promotion", "starts_at", "ends_at", "is_active")
    list_filter = ("is_active",)
    list_select_related = ("promotion",)
    search_fields = ("title", "title_en", "text")
    prepopulated_fields = {"slug": ("title",)}
    autocomplete_fields = ("promotion",)


class BonusUseInline(admin.TabularInline):
    model = BonusUse
    extra = 0
    can_delete = False
    readonly_fields = ("order", "amount")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Bonus)
class BonusAdmin(admin.ModelAdmin):
    """For answering customers' questions: bonuses are given and spent only by their rules."""

    list_display = ("created_at", "user", "kind", "book", "amount", "left", "expires_at", "is_revoked")
    list_filter = ("kind", "is_revoked")
    search_fields = ("user__username", "user__email")
    readonly_fields = ("user", "kind", "book", "year", "amount", "left", "created_at", "expires_at", "is_revoked")
    inlines = (BonusUseInline,)

    def get_queryset(self, request):
        return super().get_queryset(request).with_left().select_related("user").prefetch_related("book__authors")

    @admin.display(description=_("Left, UAH"))
    def left(self, obj):
        return obj.left

    def has_add_permission(self, request):
        return False


@admin.register(LoyaltyTier)
class LoyaltyTierAdmin(admin.ModelAdmin):
    list_display = ("min_total", "percent")


@admin.register(PromoCode)
class PromoCodeAdmin(admin.ModelAdmin):
    list_display = ("code", "kind", "value", "min_total", "ends_at", "used", "max_uses", "is_active")
    list_filter = ("is_active", "kind")
    search_fields = ("code",)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            used=Count("orders", filter=~Q(orders__status=Order.Status.CANCELLED)),
        )

    @admin.display(description=_("Used"), ordering="used")
    def used(self, promo):
        return promo.used


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    """The shop hides or deletes reviews but does not write or rewrite them."""

    list_display = ("created_at", "book", "user", "rating", "text", "is_visible")
    list_editable = ("is_visible",)
    list_filter = ("is_visible", "rating")
    search_fields = ("book__title", "user__username", "text")
    readonly_fields = ("book", "user", "rating", "text", "created_at")

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user").prefetch_related("book__authors")

    def has_add_permission(self, request):
        return False


class ReturnItemInline(admin.TabularInline):
    model = ReturnItem
    extra = 0
    can_delete = False


@admin.register(ReturnRequest)
class ReturnRequestAdmin(admin.ModelAdmin):
    """Read only: the staff handles returns on the website or through the API."""

    list_display = ("id", "order", "status", "reason", "refund", "created_at")
    list_filter = ("status", "reason", "created_at")
    search_fields = ("order__id", "order__email")
    inlines = (ReturnItemInline,)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Refund)
class RefundAdmin(admin.ModelAdmin):
    """Read only: refunds are sent automatically, and the staff deals with the failed ones."""

    list_display = ("id", "order", "return_request", "amount", "status", "error", "created_at", "updated_at")
    list_filter = ("status", "created_at")
    search_fields = ("order__id", "order__email", "stripe_refund_id")
    fields = (
        "order", "return_request", "amount", "status", "stripe_refund_id", "error", "created_at", "updated_at",
    )
    readonly_fields = fields
    actions = ("retry", "mark_done")

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("order", "return_request")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_handle_permission(self, request):
        return request.user.has_perm("catalog.handle_refund")

    def _apply(self, request, refunds, change):
        for refund in refunds:
            try:
                change(refund)
            except RefundError as error:
                self.message_user(request, f"{refund.pk}: {error}", messages.ERROR)
            else:
                refund.refresh_from_db()
                failed = refund.status == Refund.Status.FAILED
                self.message_user(
                    request, f"{refund.pk}: {describe(refund)}", messages.WARNING if failed else messages.INFO,
                )

    @admin.action(description=_("Send failed refunds again"), permissions=["handle"])
    def retry(self, request, queryset):
        self._apply(request, queryset, retry_refund)

    @admin.action(description=_("The money has been returned by hand"), permissions=["handle"])
    def mark_done(self, request, queryset):
        self._apply(request, queryset, mark_refunded)


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ("created_at", "book", "change", "reason", "order")
    list_filter = ("reason", "created_at")
    search_fields = ("book__title", "order__id")

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("order").prefetch_related("book__authors")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
