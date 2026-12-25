"""Shopping cart: in the session for guests, in the database (shared with the API) for users.

The paper and the electronic edition of a book are different rows; an e-book is always a single copy.
"""

import uuid

from django.db import transaction
from django.utils.translation import gettext as _

from .ebooks import check_ebook, ordered_ebooks
from .models import Book, CartItem
from .models import Cart as StoredCart


def get_cart(request):
    return UserCart(request.user) if request.user.is_authenticated else SessionCart(request.session)


class BaseCart:
    user = None

    def __iter__(self):
        return self.items()

    def items(self, lock=False):
        """Yield cart rows; ``lock=True`` row-locks the books (use inside ``atomic()``)."""
        quantities = self.quantities()
        books = (Book.objects.select_for_update() if lock else Book.objects).with_sale().in_bulk(
            {book_id for book_id, _electronic in quantities},
        )
        has_ebooks = any(electronic for _book_id, electronic in quantities)
        ordered = ordered_ebooks(self.user) if has_ebooks and self.user else set()
        for (book_id, electronic), quantity in quantities.items():
            book = books.get(book_id)
            goods = book.edition(electronic) if book else None
            if electronic:
                available = bool(book and book.has_ebook and book_id not in ordered)
            else:
                available = bool(book and quantity <= book.stock)
            yield {
                "book_id": book_id,
                "book": book,
                "electronic": electronic,
                "goods": goods,  # what is sold and priced: the book or its ``Ebook``
                "quantity": quantity,
                "total": goods.sale_price * quantity if book else None,
                "available": available,
            }


class SessionCart(BaseCart):
    session_key = "book_cart"

    def __init__(self, session):
        self.session = session
        self.data = session.get(self.session_key, {"items": {}})

    def quantities(self):
        return {
            (int(key.removesuffix("e")), key.endswith("e")): quantity for key, quantity in self.data["items"].items()
        }

    @staticmethod
    def _key(book_id, electronic):
        return f"{book_id}e" if electronic else str(book_id)

    def add(self, book, quantity=1, electronic=False):
        items, key = self.data["items"], self._key(book.pk, electronic)
        if electronic:
            check_ebook(None, book)
        items[key] = _checked(book, items.get(key, 0), quantity, electronic)
        self.session[self.session_key] = self.data

    def set(self, book, quantity, electronic=False):
        """Replace the quantity of a book that is already in the cart."""
        _current(self, book, electronic)
        self.data["items"][self._key(book.pk, electronic)] = _checked(book, 0, quantity, electronic)
        self.session[self.session_key] = self.data

    def remove(self, book_id, electronic=False):
        if self.data["items"].pop(self._key(book_id, electronic), None) is not None:
            self.session[self.session_key] = self.data

    def clear(self):
        self.session.pop(self.session_key, None)
        self.data = {"items": {}}


class UserCart(BaseCart):
    def __init__(self, user):
        self.user = user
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
        rows = self.stored.items.values_list("book_id", "electronic", "quantity")
        return {(book_id, electronic): quantity for book_id, electronic, quantity in rows}

    def add(self, book, quantity=1, electronic=False):
        with transaction.atomic():
            self.lock()
            if electronic:
                check_ebook(self.user, book)
            edition = {"book": book, "electronic": electronic}
            item = self.stored.items.filter(**edition).first() or CartItem(cart=self.stored, quantity=0, **edition)
            item.quantity = _checked(book, item.quantity, quantity, electronic)
            item.save()
            self.stored.touch()

    def set(self, book, quantity, electronic=False):
        """Replace the quantity of a book that is already in the cart."""
        with transaction.atomic():
            self.lock()
            if _current(self, book, electronic) != _checked(book, 0, quantity, electronic):
                self.stored.items.filter(book=book, electronic=electronic).update(quantity=quantity)
                self.stored.touch()

    def remove(self, book_id, electronic=False):
        with transaction.atomic():
            self.lock()
            if self.stored.items.filter(book_id=book_id, electronic=electronic).delete()[0]:
                self.stored.touch()

    def clear(self):
        with transaction.atomic():
            self.lock()
            self.stored.items.all().delete()
            self.stored.touch()


def _current(cart, book, electronic):
    quantity = cart.quantities().get((book.pk, electronic))
    if quantity is None:
        raise ValueError(_("This book is no longer in your cart."))
    return quantity


def _checked(book, current, added, electronic):
    if electronic:
        if added != 1:
            raise ValueError(_("One copy of an e-book is enough."))
        return 1  # adding it again changes nothing
    if added < 1 or current + added > book.stock:
        raise ValueError(_("Not enough copies in stock."))
    return current + added


def merge_session_cart(sender, request, user, **kwargs):
    """After login move the guest's cart into the user's one, up to the available stock."""
    guest = SessionCart(request.session) if hasattr(request, "session") else None
    if not guest or not guest.quantities():
        return
    cart = UserCart(user)
    in_cart, ordered = cart.quantities(), ordered_ebooks(user)
    for row in guest:
        if row["electronic"]:
            if row["available"] and row["book_id"] not in ordered:
                cart.add(row["book"], electronic=True)
        elif row["book"]:
            free = row["book"].stock - in_cart.get((row["book_id"], False), 0)
            if free > 0:
                cart.add(row["book"], min(row["quantity"], free))
    guest.clear()
