from django_filters import rest_framework as filters

from catalog.models import Book, Order


class BookFilter(filters.FilterSet):
    category = filters.CharFilter(field_name="category__slug")
    author = filters.CharFilter(lookup_expr="icontains")
    price_min = filters.NumberFilter(field_name="price", lookup_expr="gte")
    price_max = filters.NumberFilter(field_name="price", lookup_expr="lte")
    in_stock = filters.BooleanFilter(method="filter_in_stock")

    class Meta:
        model = Book
        fields = ("category", "author", "price_min", "price_max", "in_stock")

    def filter_in_stock(self, queryset, name, value):
        return queryset.filter(stock__gt=0) if value else queryset.filter(stock=0)


class OrderFilter(filters.FilterSet):
    paid = filters.BooleanFilter(field_name="paid_at", lookup_expr="isnull", exclude=True)
    created_after = filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    created_before = filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = Order
        fields = ("paid", "created_after", "created_before")
