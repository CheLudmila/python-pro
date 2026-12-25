"""Приклади ORM, які можна повторно використати у майбутніх views."""

from django.db.models import Avg, Count, Exists, OuterRef, Q, Sum

from .models import Author, Book, Category, Publisher


def available_books(max_price=None):
    """filter: книги в наявності з необов'язковою верхньою межею ціни."""
    books = Book.objects.with_related().filter(stock__gt=0)
    if max_price is not None:
        books = books.filter(final_price__lte=max_price)
    return books


def search_books(term):
    """Q + Exists: пошук за назвою АБО автором; книга з кількома авторами не дублюється."""
    authors = Author.objects.filter(books=OuterRef("pk"), name__icontains=term)
    english = Author.objects.filter(books=OuterRef("pk"), name_en__icontains=term)
    return Book.objects.with_related().filter(
        Q(title__icontains=term) | Q(title_en__icontains=term) | Exists(authors) | Exists(english),
    )


def category_statistics():
    """annotate: кількість книг, середня ціна й залишок у кожній категорії."""
    return Category.objects.annotate(
        book_count=Count("books"),
        available_count=Count("books", filter=Q(books__stock__gt=0)),
        average_price=Avg("books__price"),
        total_stock=Sum("books__stock", default=0),
    )


def authors_with_book_count():
    return Author.objects.annotate(book_count=Count("books")).order_by("name", "pk")


def publishers_with_book_count():
    return Publisher.objects.annotate(book_count=Count("books")).order_by("name", "pk")
