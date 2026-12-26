from datetime import timedelta
from math import ceil

from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from accounts.forms import StyledFormMixin
from catalog.checkout import CheckoutForm
from catalog.localized import local_order
from catalog.models import Book

from .models import Lot


class BidForm(StyledFormMixin, forms.Form):
    amount = forms.DecimalField(label=_("Your bid, UAH"), max_digits=10, decimal_places=2, min_value=0)

    def __init__(self, *args, least=None, **kwargs):
        super().__init__(*args, **kwargs)
        if least is not None:  # only a hint for the browser: the rules check the price of the moment
            self.fields["amount"].widget.attrs["min"] = str(least)


class LotCheckoutForm(CheckoutForm):
    """The usual checkout without what does not apply to auctions."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("order_id", "promo_code", "use_bonuses"):
            self.fields.pop(name, None)


class ShopTimeInput(forms.DateTimeInput):
    """The browser's own date and time picker."""

    input_type = "datetime-local"

    def __init__(self):
        super().__init__(format="%Y-%m-%dT%H:%M")


UNITS = [(1, _("minutes")), (60, _("hours")), (24 * 60, _("days"))]


class LengthWidget(forms.MultiWidget):
    template_name = "auctions/length_widget.html"

    def __init__(self):
        super().__init__([
            forms.NumberInput(attrs={"class": "form-control", "min": 0, "aria-label": _("How many")}),
            forms.Select(choices=UNITS, attrs={"class": "form-select", "aria-label": _("Unit of time")}),
        ])

    def decompress(self, value):
        """Show a time in the largest unit that fits without a rest."""
        if value is None:
            return [None, 1]
        minutes = ceil(value.total_seconds() / 60)
        unit = next(size for size, _name in reversed(UNITS) if minutes % size == 0) if minutes else 1
        return [minutes // unit, unit]


class LengthField(forms.MultiValueField):
    """A length of time as a number and a unit."""

    widget = LengthWidget

    def __init__(self, *, least=1, **kwargs):
        fields = (
            forms.IntegerField(min_value=least, max_value=1000),
            forms.TypedChoiceField(choices=UNITS, coerce=int),
        )
        super().__init__(fields, **kwargs)

    def compress(self, data_list):
        return timedelta(minutes=data_list[0] * data_list[1]) if data_list and all(data_list) else timedelta(0)


class LotForm(StyledFormMixin, forms.ModelForm):
    """Planning of an auction: the manager says how long it takes, the dates are counted from that.

    Only the description of a published lot can be changed.
    """

    entries_length = LengthField(label=_("How long to accept entries"), initial=timedelta(days=1))
    bidding_length = LengthField(label=_("How long the bidding lasts"), initial=timedelta(days=1))
    entries_from = forms.DateTimeField(
        label=_("When to begin"), required=False, widget=ShopTimeInput,
        help_text=_("Leave it empty to begin right after publishing."),
    )
    pause = LengthField(
        label=_("Pause between the entries and the bidding"), least=0, required=False, initial=timedelta(0),
    )

    class Meta:
        model = Lot
        fields = ("book", "text", "text_en", "min_bid", "step_value", "step_kind")
        labels = {"step_kind": _("The step is counted"), "step_value": _("Bid step: how much a new bid must be higher")}
        help_texts = {"step_value": ""}
        widgets = {
            "text": forms.Textarea(attrs={"rows": 3}), "text_en": forms.Textarea(attrs={"rows": 3}),
            "step_kind": forms.RadioSelect,
        }

    def __init__(self, *args, instance=None, initial=None, **kwargs):
        if instance:
            initial = {**self.lengths(instance), **(initial or {})}
            if instance.entries_from > timezone.now():
                initial["entries_from"] = instance.entries_from
        super().__init__(*args, instance=instance, initial=initial, **kwargs)
        self.is_draft = self.instance.status == Lot.Status.DRAFT
        if not self.is_draft:
            for name in set(self.fields) - {"text", "text_en"}:
                del self.fields[name]
            return
        for name in ("entries_length", "bidding_length", "pause", "step_kind"):
            self.fields[name].widget.attrs.pop("class", None)  # it is for one input, and here are several
        books = Book.objects.filter(stock__gt=0) | Book.objects.filter(pk=self.instance.book_id)
        self.fields["book"].queryset = books.prefetch_related("authors").order_by(local_order("title"), "pk")
        self.fields["book"].empty_label = _("Choose a book")
        self.fields["book"].help_text = _("Only the books in stock. One copy will be reserved for the auction.")

    @staticmethod
    def lengths(lot):
        return {
            "entries_length": lot.entries_until - lot.entries_from, "pause": lot.starts_at - lot.entries_until,
            "bidding_length": lot.ends_at - lot.starts_at,
        }

    def clean(self):
        data = super().clean()
        if self.is_draft and "entries_length" in data and "bidding_length" in data and "pause" in data:
            lot = self.instance
            lot.entries_from = data.get("entries_from") or timezone.now()
            try:
                lot.entries_until = lot.entries_from + data["entries_length"]
                lot.starts_at = lot.entries_until + data["pause"]
                lot.ends_at = lot.starts_at + data["bidding_length"]
            except OverflowError:  # after the year 9999
                self.add_error("entries_from", self.fields["entries_from"].error_messages["invalid"])
        return data
