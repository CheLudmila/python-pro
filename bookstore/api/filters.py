from django_filters import rest_framework as filters

from catalog.models import Book, News, Offer, Order, Refund, ReturnRequest
from catalog.offers import offer_books


class BookFilter(filters.FilterSet):
    category = filters.CharFilter(field_name="category__slug")
    author = filters.CharFilter(field_name="authors__name", lookup_expr="icontains", distinct=True)
    author_id = filters.NumberFilter(field_name="authors")
    publisher = filters.NumberFilter(field_name="publisher")
    language = filters.ChoiceFilter(choices=Book.Language.choices)
    year_min = filters.NumberFilter(field_name="year", lookup_expr="gte")
    year_max = filters.NumberFilter(field_name="year", lookup_expr="lte")
    price_min = filters.NumberFilter(field_name="final_price", lookup_expr="gte")
    price_max = filters.NumberFilter(field_name="final_price", lookup_expr="lte")
    in_stock = filters.BooleanFilter(method="filter_in_stock")
    on_sale = filters.BooleanFilter(method="filter_on_sale")
    ebook = filters.BooleanFilter(method="filter_ebook")
    offer = filters.NumberFilter(method="filter_offer", help_text="Books of a running offer, by its id.")

    class Meta:
        model = Book
        fields = (
            "category", "author", "author_id", "publisher", "language", "year_min", "year_max",
            "price_min", "price_max", "in_stock", "on_sale", "ebook", "offer",
        )

    def filter_in_stock(self, queryset, name, value):
        return queryset.filter(stock__gt=0) if value else queryset.filter(stock=0)

    def filter_on_sale(self, queryset, name, value):
        return queryset.filter(sale__gt=0) if value else queryset.filter(sale=0)

    def filter_offer(self, queryset, name, value):
        offer = Offer.objects.running().filter(pk=value).first()
        return queryset.filter(pk__in=offer_books(offer).values("pk")) if offer else queryset.none()

    def filter_ebook(self, queryset, name, value):
        return queryset.with_ebook() if value else queryset.exclude(pk__in=Book.objects.with_ebook().values("pk"))


class NewsFilter(filters.FilterSet):
    closed = filters.BooleanFilter()
    running = filters.BooleanFilter(method="filter_running")

    class Meta:
        model = News
        fields = ("closed", "running")

    def filter_running(self, queryset, name, value):
        running = News.objects.running().values("pk")
        return queryset.filter(pk__in=running) if value else queryset.exclude(pk__in=running)


class OfferFilter(filters.FilterSet):
    running = filters.BooleanFilter(method="filter_running")

    class Meta:
        model = Offer
        fields = ("running", "slug")

    def filter_running(self, queryset, name, value):
        running = Offer.objects.running().values("pk")
        return queryset.filter(pk__in=running) if value else queryset.exclude(pk__in=running)


class OrderFilter(filters.FilterSet):
    paid = filters.BooleanFilter(field_name="paid_at", lookup_expr="isnull", exclude=True)
    created_after = filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    created_before = filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = Order
        fields = ("status", "paid", "created_after", "created_before")


class RefundFilter(filters.FilterSet):
    class Meta:
        model = Refund
        fields = ("status", "order")


class ReturnFilter(filters.FilterSet):
    class Meta:
        model = ReturnRequest
        fields = ("status", "reason", "order")
