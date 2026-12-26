from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Max
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import ListView

from catalog.orders import OrderError
from catalog.pricing import CheckoutError

from .forms import BidForm, LotCheckoutForm
from .models import Lot, Participant
from .rules import buy, decline, place_bid, tick

SHOWN_BIDS = 20


class LotListView(ListView):
    """Auctions that take bids, the nearest first; ``?state=past`` shows the finished ones."""

    template_name = "auctions/lot_list.html"
    context_object_name = "lots"
    paginate_by = 12

    def get_queryset(self):
        tick()
        self.past = self.request.GET.get("state") == "past"
        lots = Lot.objects.public().with_details()
        running = Lot.objects.running().values("pk")
        if self.past:
            return lots.exclude(pk__in=running).order_by("-ends_at", "-pk")
        return lots.filter(pk__in=running).order_by("ends_at", "pk")

    def get_context_data(self, **kwargs):
        return super().get_context_data(past=self.past, **kwargs)


class MyAuctionsView(LoginRequiredMixin, ListView):
    """Auctions the current user takes part in."""

    template_name = "accounts/auctions.html"
    context_object_name = "entries"
    paginate_by = 10

    def get_queryset(self):
        tick()
        return (
            Participant.objects.filter(user=self.request.user).select_related("lot__book", "lot__offered_to")
            .annotate(my_amount=Max("bids__amount")).order_by("-lot__ends_at", "-pk")
        )


def _visible_lot(request, pk):
    """The lot with its present stage; drafts are a 404 for customers."""
    tick(pk)
    lots = Lot.objects if request.user.has_perm("auctions.view_lot") else Lot.objects.public()
    return get_object_or_404(lots.with_details(), pk=pk)


def _render_lot(request, lot, bid_form=None, checkout_form=None):
    user = request.user
    me = lot.participants.filter(user=user).first() if user.is_authenticated else None
    can_buy = bool(me and lot.status == Lot.Status.PAYMENT and lot.offered_to_id == me.pk)
    can_bid = lot.takes_entries or bool(me and lot.takes_raises)
    if can_buy and not me.order_id and checkout_form is None:
        checkout_form = LotCheckoutForm(user=user, initial={"email": user.email})
    if can_bid and bid_form is None:
        amount = me.best_amount if me and lot.takes_entries else lot.next_amount
        bid_form = BidForm(initial={"amount": amount}, least=lot.next_amount)
    leading = bool(me and lot.shows_bids and lot.top_bid and lot.top_bid.participant_id == me.pk)
    bids = lot.bids()[:SHOWN_BIDS] if lot.shows_bids else []
    # The page replaces its live parts only when this changes, so it does not disturb a person who is typing.
    version = "-".join(map(str, (
        lot.stage, lot.participant_count, lot.top_bid.pk if lot.shows_bids and lot.top_bid else 0,
        lot.offered_to_id, me.pk if me else 0, me.best_amount if me else 0, me.order_id if me else 0,
        can_bid,
    )))
    template = "auctions/_live.html" if request.headers.get("X-Live-Poll") else "auctions/lot_detail.html"
    return render(request, template, {
        "lot": lot, "me": me, "leading": leading, "bids": bids, "can_buy": can_buy, "can_bid": can_bid,
        "bid_form": bid_form, "form": checkout_form, "version": version,
    })


@never_cache
@require_GET
def lot_detail(request, pk):
    """One lot. With the ``X-Live-Poll`` header only the parts that change are returned."""
    return _render_lot(request, _visible_lot(request, pk))


@login_required
@require_POST
def lot_bid(request, pk):
    """POST: make or change an entry, or raise the price once the bidding has started."""
    lot = _visible_lot(request, pk)
    form = BidForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Enter the amount of your bid in UAH."))
    else:
        try:
            bid = place_bid(lot, request.user, form.cleaned_data["amount"])
            if bid.is_entry:
                messages.success(request, _("Your entry is accepted. We will write to you when the bidding starts."))
            else:
                messages.success(request, _("Your bid is accepted. It is the highest now."))
        except OrderError as error:
            messages.error(request, str(error))
    return redirect(lot)


@login_required
@require_POST
def lot_buy(request, pk):
    """POST: the winner chooses the delivery and gets an order to pay for."""
    lot = _visible_lot(request, pk)
    form = LotCheckoutForm(request.POST, user=request.user)
    if not form.is_valid():
        return _render_lot(request, lot, checkout_form=form)
    try:
        order = buy(
            lot, request.user, form.cleaned_data["email"], form.cleaned_data.get("delivery_method"),
            form.cleaned_data.get("address"),
        )
    except CheckoutError as error:
        form.add_error(error.field if error.field in form.fields else None, str(error))
        return _render_lot(request, lot, checkout_form=form)
    except OrderError as error:
        messages.error(request, str(error))
        return redirect(lot)
    return redirect("catalog:order_detail", order_id=order.pk)


@login_required
@require_POST
def lot_decline(request, pk):
    """POST: give up the right to buy the book."""
    lot = _visible_lot(request, pk)
    try:
        decline(lot, request.user)
        messages.info(request, _("You have given the book up."))
    except OrderError as error:
        messages.error(request, str(error))
    return redirect(lot)
