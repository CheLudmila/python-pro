"""Shopping cart: in the session for guests, in the database (shared with the API) for users."""

import uuid

from django.db import transaction
from django.utils.translation import gettext as _

from .models import Book, CartItem
from .models import Cart as StoredCart


def get_cart(request):
    return UserCart(request.user) if request.user.is_authenticated else SessionCart(request.session)


class BaseCart:
    def __iter__(self):
        return self.items()

    def items(self, lock=False):
        """Yield cart rows; ``lock=True`` row-locks the books (use inside ``atomic()``)."""
        quantities = self.quantities()
        books = (Book.objects.select_for_update() if lock else Book.objects).with_sale().in_bulk(quantities)
        for book_id, quantity in quantities.items():
            book = books.get(book_id)
            yield {
                "book_id": book_id,
                "book": book,
                "quantity": quantity,
                "total": book.sale_price * quantity if book else None,
                "available": bool(book and quantity <= book.stock),
            }


class SessionCart(BaseCart):
    session_key = "book_cart"

    def __init__(self, session):
        self.session = session
        self.data = session.get(self.session_key, {"items": {}})

    def quantities(self):
        return {int(book_id): quantity for book_id, quantity in self.data["items"].items()}

    def add(self, book, quantity=1):
        items = self.data["items"]
        items[str(book.pk)] = _checked(book, items.get(str(book.pk), 0), quantity)
        self.session[self.session_key] = self.data

    def set(self, book, quantity):
        """Replace the quantity of a book that is already in the cart."""
        _current(self, book)
        self.data["items"][str(book.pk)] = _checked(book, 0, quantity)
        self.session[self.session_key] = self.data

    def remove(self, book_id):
        if self.data["items"].pop(str(book_id), None) is not None:
            self.session[self.session_key] = self.data

    def clear(self):
        self.session.pop(self.session_key, None)
        self.data = {"items": {}}


class UserCart(BaseCart):
    def __init__(self, user):
        self.stored, _created = StoredCart.objects.get_or_create(user=user)

    def lock(self):
        """Serialize changes of this cart; use inside ``atomic()``, before the books are locked."""
        self.stored = StoredCart.objects.select_for_update().get(pk=self.stored.pk)

    @property
    def order_id(self):
        """Id of the order this very cart will become; it changes whenever the cart does."""
        if self.stored.order_id is None:
            StoredCart.objects.filter(pk=self.stored.pk, order_id=None).update(order_id=uuid.uuid4())
            self.stored.refresh_from_db()
        return self.stored.order_id

    def quantities(self):
        return dict(self.stored.items.values_list("book_id", "quantity"))

    def add(self, book, quantity=1):
        with transaction.atomic():
            self.lock()
            item = self.stored.items.filter(book=book).first() or CartItem(cart=self.stored, book=book, quantity=0)
            item.quantity = _checked(book, item.quantity, quantity)
            item.save()
            self.stored.touch()

    def set(self, book, quantity):
        """Replace the quantity of a book that is already in the cart."""
        with transaction.atomic():
            self.lock()
            if _current(self, book) != _checked(book, 0, quantity):
                self.stored.items.filter(book=book).update(quantity=quantity)
                self.stored.touch()

    def remove(self, book_id):
        with transaction.atomic():
            self.lock()
            if self.stored.items.filter(book_id=book_id).delete()[0]:
                self.stored.touch()

    def clear(self):
        with transaction.atomic():
            self.lock()
            self.stored.items.all().delete()
            self.stored.touch()


def _current(cart, book):
    quantity = cart.quantities().get(book.pk)
    if quantity is None:
        raise ValueError(_("This book is no longer in your cart."))
    return quantity


def _checked(book, current, added):
    if added < 1 or current + added > book.stock:
        raise ValueError(_("Not enough copies in stock."))
    return current + added


def merge_session_cart(sender, request, user, **kwargs):
    """After login move the guest's cart into the user's one, up to the available stock."""
    guest = SessionCart(request.session) if hasattr(request, "session") else None
    if not guest or not guest.quantities():
        return
    cart = UserCart(user)
    in_cart = cart.quantities()
    for row in guest:
        if row["book"]:
            free = row["book"].stock - in_cart.get(row["book_id"], 0)
            if free > 0:
                cart.add(row["book"], min(row["quantity"], free))
    guest.clear()
