"""What else to offer on the page of a book. The website and the API use the same rules."""

from django.db.models import Count, Exists, F, OuterRef, Q

from .models import Author, Book, Order, OrderItem

LIMIT = 3
# One buyer's basket is a coincidence, and it would also show what that person has bought.
MIN_BUYERS = 2


def _on_sale_now():
    """Books that can be bought: there are copies in stock or an e-book."""
    ebooks = Book.objects.with_ebook().values("pk")
    return Book.objects.with_related().filter(Q(stock__gt=0) | Q(pk__in=ebooks))


def bought_together(book, limit=LIMIT):
    """Books from the same paid orders; those chosen by more different buyers come first."""
    orders = Order.objects.filter(paid_at__isnull=False, items__book=book).exclude(status=Order.Status.CANCELLED)
    pairs = OrderItem.objects.filter(
        order__in=orders.order_by().values("pk"), book__in=_on_sale_now().order_by().values("pk"),
    ).exclude(book=book)
    found = pairs.order_by().values("book").annotate(buyers=Count("order__user", distinct=True)).filter(
        buyers__gte=MIN_BUYERS,
    ).order_by("-buyers", "book")
    places = [row["book"] for row in found[:limit]]
    books = Book.objects.with_related().in_bulk(places)
    return [books[pk] for pk in places if pk in books]


def similar_books(book, exclude=(), limit=LIMIT):
    """Books of the same authors, then of the same category: in the same language and better rated first."""
    shared = Author.objects.filter(books=OuterRef("pk")).filter(pk__in=book.authors.order_by().values("pk"))
    return list(
        _on_sale_now().alias(
            same_author=Exists(shared),
            same_category=Exists(Book.objects.filter(pk=OuterRef("pk"), category=book.category_id)),
            same_language=Exists(Book.objects.filter(pk=OuterRef("pk"), language=book.language)),
        ).filter(Q(same_author=True) | Q(category=book.category_id))
        .exclude(pk__in=[book.pk, *(other.pk for other in exclude)])
        .order_by(
            "-same_author", "-same_category", "-same_language", F("average_rating").desc(nulls_last=True),
            "-review_count", "title", "pk",
        )[:limit],
    )


def recommendations(book):
    """Both lists; a book is never in both of them."""
    together = bought_together(book)
    return {"bought_together": together, "similar": similar_books(book, exclude=together)}
