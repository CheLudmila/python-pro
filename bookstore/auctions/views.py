from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db.models import Max
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import CreateView, ListView, UpdateView

from catalog.orders import OrderError
from catalog.pricing import CheckoutError

from .forms import BidForm, LotCheckoutForm, LotForm
from .models import Lot, Participant
from .rules import buy, cancel, decline, place_bid, publish, tick

SHOWN_BIDS = 20
QUICK_STEPS = (0, 1, 4)  # the ready buttons: the least bid and so many steps more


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
    """Auctions the current user takes part in: a tab of the section and a page of the account."""

    template_name = "auctions/my_bids.html"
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


def _steps(lot):
    """The three stages of an auction as ``(title, dates, done | now | next)``; not for lots without a sale."""
    status = lot.status
    if status in (Lot.Status.DRAFT, Lot.Status.UNSOLD, Lot.Status.CANCELLED):
        return []
    if status == Lot.Status.OPEN:
        current = 0 if timezone.now() < lot.entries_until else 1
    else:
        current = {Lot.Status.TRADING: 1, Lot.Status.PAYMENT: 2}.get(status, 3)

    def period(begin, end):
        begin, end = timezone.localtime(begin), timezone.localtime(end)
        last = "H:i" if begin.date() == end.date() else "d.m H:i"
        return f"{date_format(begin, 'd.m H:i')} – {date_format(end, last)}"

    stages = [
        (_("1. Entries"), period(lot.entries_from, lot.entries_until)),
        (_("2. Bidding"), period(lot.starts_at, lot.ends_at)),
        (_("3. Payment by the winner"), ""),
    ]
    return [
        (title, dates, "done" if number < current else "now" if number == current else "next")
        for number, (title, dates) in enumerate(stages)
    ]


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
        "steps": _steps(lot), "quick_amounts": [lot.next_amount + lot.step * count for count in QUICK_STEPS],
        "entries_ahead": lot.status == Lot.Status.OPEN and timezone.now() < lot.entries_from,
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


class LotPlanView(PermissionRequiredMixin, ListView):
    """For the staff: every lot with its drafts and what can be done with it."""

    permission_required = "auctions.view_lot"
    template_name = "auctions/lot_plan.html"
    context_object_name = "lots"
    paginate_by = 20

    def get_queryset(self):
        tick()
        return Lot.objects.with_details().order_by("-pk")


class LotFormMixin(PermissionRequiredMixin):
    """Planning of one lot; the ``publish`` button also shows it to customers."""

    model = Lot
    form_class = LotForm
    template_name = "auctions/lot_form.html"

    def get_context_data(self, **kwargs):
        # Minutes for the entries and for the bidding.
        presets = [
            (3, 5, _("Quick check: 3 min + 5 min")), (10, 10, _("10 min + 10 min")), (60, 60, _("1 hour + 1 hour")),
            (24 * 60, 24 * 60, _("1 day + 1 day")), (7 * 24 * 60, 24 * 60, _("A week + 1 day")),
        ]
        return super().get_context_data(
            now=timezone.localtime().strftime("%Y-%m-%dT%H:%M:%S"), presets=presets,
            payment_hours=settings.AUCTION_PAYMENT_HOURS,
            is_draft=self.object is None or self.object.status == Lot.Status.DRAFT, **kwargs,
        )

    def form_valid(self, form):
        self.object = form.save()
        if "publish" not in self.request.POST or not self.request.user.has_perm("auctions.change_lot"):
            messages.success(self.request, _("The lot has been saved."))
            return redirect("auctions:lot_plan" if self.object.status == Lot.Status.DRAFT else self.object)
        try:
            publish(self.object)
        except OrderError as error:  # the lot stays a draft
            messages.error(self.request, str(error))
            return redirect("auctions:lot_update", pk=self.object.pk)
        messages.success(self.request, _("The auction has been published."))
        return redirect(self.object)


class LotCreateView(LotFormMixin, CreateView):
    """Plan a new auction; ``?copy=<id>`` repeats an old one from now on, ``?book=<id>`` chooses the book."""

    permission_required = "auctions.add_lot"

    def get_initial(self):
        copy, book = (self.request.GET.get(name, "") for name in ("copy", "book"))
        old = Lot.objects.filter(pk=copy).first() if copy.isdecimal() else None
        if old:
            names = ("book", "min_bid", "step_kind", "step_value", "text", "text_en")
            return {name: getattr(old, name) for name in names} | LotForm.lengths(old)
        return {"book": book, "step_value": 5} if book.isdecimal() else {"step_value": 5}


class LotUpdateView(LotFormMixin, UpdateView):
    permission_required = "auctions.change_lot"


def _change_lot(request, pk, change, done):
    lot = get_object_or_404(Lot, pk=pk)
    try:
        change(lot)
        messages.success(request, done)
    except OrderError as error:
        messages.error(request, str(error))
        if lot.status == Lot.Status.DRAFT:  # the form is where it can be put right
            return redirect("auctions:lot_update", pk=pk)
    return redirect("auctions:lot_plan")


@login_required
@permission_required("auctions.change_lot", raise_exception=True)
@require_POST
def lot_publish(request, pk):
    """POST: show a draft to customers. If its beginning has passed, it begins now and lasts as long as planned."""
    def publish_from_now(lot):
        late = timezone.now() - lot.entries_from
        if lot.status == Lot.Status.DRAFT and late > timedelta(0):
            for name in ("entries_from", "entries_until", "starts_at", "ends_at"):
                setattr(lot, name, getattr(lot, name) + late)
            lot.save()
        publish(lot)

    return _change_lot(request, pk, publish_from_now, _("The auction has been published."))


@login_required
@permission_required("auctions.change_lot", raise_exception=True)
@require_POST
def lot_cancel(request, pk):
    """POST: withdraw a lot and return its copy to the stock."""
    return _change_lot(request, pk, cancel, _("The auction has been cancelled."))
