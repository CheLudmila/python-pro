"""Marketing pages: a text, a picture and the books of one promotion.

An offer has no prices of its own, so its page and the cart can never disagree.
"""

from django.db.models import Q
from django.http import Http404
from django.views.generic import ListView

from .localized import local_order
from .models import Book, Offer


def offer_books(offer):
    """The books of the offer's promotion; nothing when the offer is over or has no promotion."""
    if not offer.is_running or not offer.promotion:
        return Book.objects.none()
    promotion = offer.promotion
    return Book.objects.with_related().filter(
        Q(pk__in=promotion.books.values("pk")) | Q(category__in=promotion.categories.values("pk")),
    )


class OfferListView(ListView):
    """Running offers, the newest first."""

    template_name = "catalog/offer_list.html"
    context_object_name = "offers"
    paginate_by = 12

    def get_queryset(self):
        return Offer.objects.running()


class OfferDetailView(ListView):
    """One offer with its books. An ended one says so; the staff can also open one that has not started."""

    template_name = "catalog/offer_detail.html"
    context_object_name = "books"
    paginate_by = 12

    def get_queryset(self):
        everything = self.request.user.has_perm("catalog.view_offer")
        offers = Offer.objects.all() if everything else Offer.objects.published()
        self.offer = offers.select_related("promotion").filter(slug=self.kwargs["slug"]).first()
        if self.offer is None:
            raise Http404
        return offer_books(self.offer).order_by(local_order("title"), "pk")

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            offer=self.offer, is_draft=not Offer.objects.published().filter(pk=self.offer.pk).exists(), **kwargs,
        )
