import uuid

from django.utils.translation import gettext as _

from .models import Book


class Cart:
    session_key = "book_cart"

    def __init__(self, request):
        self.session = request.session
        self.data = self.session.get(self.session_key, {"items": {}})

    @property
    def order_id(self):
        return self.data.get("order_id")

    def add(self, book, quantity=1):
        key = str(book.pk)
        items = self.data["items"]
        new_quantity = items.get(key, 0) + quantity
        if quantity < 1 or new_quantity > book.stock:
            raise ValueError(_("Not enough copies in stock."))
        items[key] = new_quantity
        self._save()

    def remove(self, book_id):
        if self.data["items"].pop(str(book_id), None) is not None:
            self._save()

    def clear(self):
        self.session.pop(self.session_key, None)
        self.data = {"items": {}}

    def _save(self):
        self.data["order_id"] = str(uuid.uuid4())
        self.session[self.session_key] = self.data

    def __iter__(self):
        return self.items()

    def items(self, lock=False):
        """Yield cart rows; ``lock=True`` row-locks the books (use inside ``atomic()``)."""
        items = self.data["items"]
        books = (Book.objects.select_for_update() if lock else Book.objects).in_bulk(items)
        for book_id, quantity in items.items():
            book = books.get(int(book_id))
            yield {
                "book_id": book_id,
                "book": book,
                "quantity": quantity,
                "total": book.price * quantity if book else None,
                "available": bool(book and quantity <= book.stock),
            }
