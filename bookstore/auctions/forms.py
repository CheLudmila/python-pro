from django import forms
from django.utils.translation import gettext_lazy as _

from accounts.forms import StyledFormMixin
from catalog.checkout import CheckoutForm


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
