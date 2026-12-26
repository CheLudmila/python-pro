from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _

from catalog.localized import local
from catalog.models import Book, Order

KOPIYKA = Decimal("0.01")
PERIODS = [
    ("entries_from", "entries_until", _("The entries must end later than they begin.")),
    ("entries_until", "starts_at", _("The auction cannot start before the entries end.")),
    ("starts_at", "ends_at", _("The auction must end later than it starts.")),
]


def check_periods(values):
    """Return ``{field: message}`` for the dates that are in a wrong order; ``values`` maps names to dates."""
    errors = {}
    for first, second, message in PERIODS:
        begin, end = values.get(first), values.get(second)
        if begin and end and (end < begin if second == "starts_at" else end <= begin):
            errors[second] = message
    return errors


class LotQuerySet(models.QuerySet):
    def public(self):
        return self.exclude(status=Lot.Status.DRAFT)

    def running(self):
        """Lots that take bids now or will take them."""
        return self.filter(status__in=(Lot.Status.OPEN, Lot.Status.TRADING))

    def due(self):
        """Lots whose stage has ended; see ``rules.tick``."""
        now = timezone.now()
        return self.filter(
            models.Q(status=Lot.Status.OPEN, starts_at__lte=now)
            | models.Q(status=Lot.Status.TRADING, ends_at__lte=now)
            | models.Q(status=Lot.Status.PAYMENT, pay_until__lte=now),
        )

    def with_details(self):
        """Load everything a lot card shows."""
        return self.select_related("book").prefetch_related("book__authors").annotate(
            participant_count=models.Count("participants", distinct=True),
            top_amount=models.Max("participants__bids__amount"),
        )


class Lot(models.Model):
    """One copy of a rare book sold by auction. Change ``status`` only through ``auctions.rules``."""

    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        OPEN = "open", _("Entries")
        TRADING = "trading", _("Bidding")
        PAYMENT = "payment", _("Awaiting the winner's payment")
        SOLD = "sold", _("Sold")
        UNSOLD = "unsold", _("Not sold")
        CANCELLED = "cancelled", _("Cancelled")

    class StepKind(models.TextChoices):
        PERCENT = "percent", _("Percent of the minimum bid")
        FIXED = "fixed", _("Fixed amount, UAH")

    book = models.ForeignKey(Book, verbose_name=_("Book"), related_name="lots", on_delete=models.PROTECT)
    text = models.TextField(
        _("Description of the copy"), max_length=5000, blank=True,
        help_text=_("The edition, the condition, what makes this copy rare."),
    )
    text_en = models.TextField(_("Description of the copy in English"), max_length=5000, blank=True)
    min_bid = models.DecimalField(
        _("Minimum bid, UAH"), max_digits=10, decimal_places=2, validators=[MinValueValidator(KOPIYKA)],
    )
    step_kind = models.CharField(_("Bid step type"), max_length=7, choices=StepKind, default=StepKind.PERCENT)
    step_value = models.DecimalField(
        _("Bid step"), max_digits=10, decimal_places=2, validators=[MinValueValidator(KOPIYKA)],
        help_text=_("In percent or in UAH, depending on the type."),
    )
    entries_from = models.DateTimeField(_("Entries from"), default=timezone.now)
    entries_until = models.DateTimeField(_("Entries until"))
    starts_at = models.DateTimeField(_("Bidding starts"))
    ends_at = models.DateTimeField(_("Bidding ends"))
    status = models.CharField(
        _("Status"), max_length=9, choices=Status, default=Status.DRAFT, db_index=True, editable=False,
    )
    # Who may buy the book now and until when; the winner first, then the second bidder.
    offered_to = models.ForeignKey(
        "Participant", verbose_name=_("Offered to"), related_name="+", on_delete=models.PROTECT,
        null=True, blank=True, editable=False,
    )
    pay_until = models.DateTimeField(_("Pay until"), null=True, blank=True, editable=False)

    objects = LotQuerySet.as_manager()

    class Meta:
        ordering = ["-starts_at", "-pk"]
        verbose_name = _("Lot")
        verbose_name_plural = _("Lots")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(min_bid__gt=0, step_value__gt=0), name="lot_amounts_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    entries_until__gt=models.F("entries_from"), starts_at__gte=models.F("entries_until"),
                    ends_at__gt=models.F("starts_at"),
                ),
                name="lot_periods_valid",
            ),
        ]

    def __str__(self):
        return local(self.book, "title")

    def clean(self):
        super().clean()
        errors = check_periods({name: getattr(self, name) for name in (
            "entries_from", "entries_until", "starts_at", "ends_at",
        )})
        if errors:
            raise ValidationError(errors)

    def get_absolute_url(self):
        return reverse("auctions:lot_detail", args=[self.pk])

    @property
    def step(self):
        """The least raise in UAH: a percent is always taken from the minimum bid, so the step never changes."""
        if self.step_kind == self.StepKind.FIXED:
            return self.step_value
        return max((self.min_bid * self.step_value / 100).quantize(KOPIYKA, ROUND_HALF_UP), KOPIYKA)

    @property
    def takes_entries(self):
        return self.status == self.Status.OPEN and self.entries_from <= timezone.now() < self.entries_until

    @property
    def takes_raises(self):
        return self.status == self.Status.TRADING and timezone.now() < self.ends_at

    @property
    def is_live(self):
        """The page can change by itself."""
        return self.status in (self.Status.OPEN, self.Status.TRADING, self.Status.PAYMENT)

    @property
    def shows_bids(self):
        """Entries are secret until the bidding starts; a cancelled lot may have never started."""
        return self.status in (self.Status.TRADING, self.Status.PAYMENT, self.Status.SOLD, self.Status.UNSOLD)

    @property
    def stage(self):
        """The status in more detail, for people."""
        if self.status == self.Status.OPEN:
            now = timezone.now()
            if now < self.entries_from:
                return _("Entries have not started yet")
            if now >= self.entries_until:
                return _("Waiting for the bidding")
        return self.get_status_display()

    def bids(self):
        """All bids, the best first; of equal entries the earlier one wins."""
        return (
            Bid.objects.filter(participant__lot=self).select_related("participant__user")
            .order_by("-amount", "created_at", "pk")
        )

    @cached_property
    def top_bid(self):
        return self.bids().first()

    @property
    def next_amount(self):
        """The least amount accepted now."""
        if self.status == self.Status.TRADING and self.top_bid:
            return self.top_bid.amount + self.step
        return self.min_bid


class Participant(models.Model):
    """A customer who has made an entry. Others see only the number."""

    lot = models.ForeignKey(Lot, verbose_name=_("Lot"), related_name="participants", on_delete=models.CASCADE)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("Customer"), related_name="auctions", on_delete=models.PROTECT,
    )
    number = models.PositiveIntegerField(_("Number"))
    language = models.CharField(max_length=10, default="uk", editable=False)
    created_at = models.DateTimeField(_("Created"), auto_now_add=True)
    # The purchase, if the book was offered to this participant.
    order = models.OneToOneField(
        Order, verbose_name=_("Order"), related_name="auction_entry", on_delete=models.PROTECT, null=True, blank=True,
    )
    is_out = models.BooleanField(_("Did not buy"), default=False)

    class Meta:
        ordering = ["number"]
        verbose_name = _("Participant")
        verbose_name_plural = _("Participants")
        constraints = [
            models.UniqueConstraint(fields=["lot", "user"], name="participant_once_per_lot"),
            models.UniqueConstraint(fields=["lot", "number"], name="participant_unique_number"),
        ]

    def __str__(self):
        return _("Participant %(number)s") % {"number": self.number}

    @cached_property
    def best_amount(self):
        return self.bids.aggregate(best=models.Max("amount"))["best"]


class Bid(models.Model):
    participant = models.ForeignKey(
        Participant, verbose_name=_("Participant"), related_name="bids", on_delete=models.CASCADE,
    )
    amount = models.DecimalField(_("Amount, UAH"), max_digits=10, decimal_places=2)
    is_entry = models.BooleanField(_("Entry"), default=False)
    created_at = models.DateTimeField(_("Date"), default=timezone.now)

    class Meta:
        ordering = ["-amount", "created_at", "pk"]
        verbose_name = _("Bid")
        verbose_name_plural = _("Bids")
        constraints = [
            models.UniqueConstraint(
                fields=["participant"], condition=models.Q(is_entry=True), name="bid_one_entry_per_participant",
            ),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="bid_amount_positive"),
        ]

    def __str__(self):
        return f"{self.amount}"
