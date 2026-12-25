"""Electronic editions: whom they belong to and how the buyer gets the file.

The files lie outside ``MEDIA_ROOT``, so the only way to them is through the views below.
"""

import os
import re

from django.contrib.auth.decorators import login_required, permission_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .localized import local
from .models import Book, Order, OrderItem

PAID = (Order.Status.PAID, Order.Status.SHIPPED, Order.Status.DELIVERED)


def ordered_ebooks(user):
    """Ids of the books whose electronic edition the user has bought or is about to pay for."""
    items = OrderItem.objects.filter(order__user=user, electronic=True).exclude(order__status=Order.Status.CANCELLED)
    return set(items.values_list("book_id", flat=True))


def check_ebook(user, book):
    """Raise ``ValueError`` if the e-book is not for sale or the user has it; guests are checked after login."""
    if not book.has_ebook:
        raise ValueError(_("This book has no electronic edition."))
    if user is not None and book.pk in ordered_ebooks(user):
        raise ValueError(_("You have already bought or ordered this e-book."))


def library(user):
    """Paid e-books of the user, the newest first."""
    return (
        OrderItem.objects.filter(order__user=user, order__status__in=PAID, electronic=True)
        .select_related("order", "book").order_by("-order__paid_at", "pk")
    )


def _file_response(file, title):
    if not file or not file.storage.exists(file.name):
        raise Http404
    title = " ".join(re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", title).split()) or "ebook"
    return FileResponse(file.open("rb"), as_attachment=True, filename=title + os.path.splitext(file.name)[1])


def ebook_response(user, order_id, item_id):
    """The file of a paid e-book from the user's own order; everything else is a 404."""
    item = get_object_or_404(library(user), order_id=order_id, pk=item_id)
    return _file_response(item.ebook_file, local(item, "title"))


@never_cache
@login_required
@require_GET
def ebook_download(request, order_id, item_id):
    return ebook_response(request.user, order_id, item_id)


@never_cache
@login_required
@permission_required("catalog.change_book", raise_exception=True)
@require_GET
def ebook_file(request, name):
    """The link next to the file field in the book form and in the admin."""
    book = get_object_or_404(Book, ebook_file=name)
    return _file_response(book.ebook_file, local(book, "title"))
