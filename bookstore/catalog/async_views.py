"""Async views: JSON API on top of the async ORM (``aget``, ``async for``, ``acount``)."""

from django.http import Http404, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from .models import Book, Order
from .queries import category_statistics, search_books


def _book_payload(book):
    return {
        "id": book.pk,
        "title": book.title,
        "author": book.author_names,
        "price": str(book.price),
        "sale_price": str(book.sale_price),
        "stock": book.stock,
        "category": book.category.name,
    }


@require_GET
async def book_search_api(request):
    """Search by title/author with optional ``in_stock`` filter; async iteration over a queryset."""
    term = request.GET.get("q", "").strip()
    books = Book.objects.with_related()
    if term:
        books = search_books(term)
    if request.GET.get("in_stock") in {"1", "true"}:
        books = books.filter(stock__gt=0)
    results = [_book_payload(book) async for book in books[:50]]
    return JsonResponse({"count": len(results), "results": results})


@require_GET
async def book_detail_api(request, pk):
    """Single book via ``aget``."""
    try:
        book = await Book.objects.with_related().aget(pk=pk)
    except Book.DoesNotExist as error:
        raise Http404(_("Book not found.")) from error
    return JsonResponse(_book_payload(book))


@require_GET
async def catalog_stats_api(request):
    """Aggregated statistics: ``acount``, ``aexists`` and an annotated queryset."""
    categories = [
        {
            "name": category.name,
            "books": category.book_count,
            "available": category.available_count,
            "total_stock": category.total_stock,
            "average_price": str(round(category.average_price, 2)) if category.average_price is not None else None,
        }
        async for category in category_statistics()
    ]
    return JsonResponse({
        "books": await Book.objects.acount(),
        "in_stock": await Book.objects.filter(stock__gt=0).acount(),
        "has_sold_out": await Book.objects.filter(stock=0).aexists(),
        "categories": categories,
    })


@require_GET
async def my_orders_api(request):
    """Orders of the current user (async auth through ``request.auser``)."""
    user = await request.auser()
    if not user.is_authenticated:
        return JsonResponse({"detail": _("Authentication required.")}, status=401)
    orders = []
    async for order in Order.objects.filter(user=user).prefetch_related("items"):
        orders.append({
            "id": str(order.pk),
            "email": order.email,
            "paid": order.paid_at is not None,
            "total": str(order.total),
        })
    return JsonResponse({"count": len(orders), "results": orders})
