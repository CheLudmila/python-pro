"""Demo payment for the learning shop: works without Stripe keys, never contacts a bank or stores a card."""

import re

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, gettext_noop
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from accounts.forms import StyledFormMixin

from .models import Order
from .orders import OrderError, change_status

# Stored in English and translated when it is shown.
DEMO_PAYMENT = gettext_noop("Demo payment")

# Card number: why the "bank" refuses it, or None if the payment goes through.
DEMO_CARDS = {
    "4242424242424242": None,
    "4000000000000002": gettext_lazy("The bank declined the card. Try another one."),
    "4000000000009995": gettext_lazy("There is not enough money on the card."),
}


class PaymentDeclined(Exception):
    """The "bank" refused the card; the order still awaits payment."""


def demo_payment_enabled():
    """Real keys always win, so that nobody can get an order without paying in a real shop."""
    return settings.DEMO_PAYMENT and not settings.STRIPE_SECRET_KEY and not settings.STRIPE_WEBHOOK_SECRET


class DemoCardForm(StyledFormMixin, forms.Form):
    card_number = forms.CharField(
        label=gettext_lazy("Card number"), max_length=25,
        widget=forms.TextInput(attrs={"autocomplete": "off", "inputmode": "numeric"}),
    )
    expiry = forms.CharField(
        label=gettext_lazy("Valid until (MM/YY)"), max_length=5,
        widget=forms.TextInput(attrs={"autocomplete": "off", "placeholder": "12/30"}),
    )
    cvc = forms.CharField(
        label=gettext_lazy("CVC"), max_length=3,
        widget=forms.PasswordInput(attrs={"autocomplete": "off", "inputmode": "numeric"}),
    )

    def clean_card_number(self):
        number = re.sub(r"[ -]", "", self.cleaned_data["card_number"])
        if number not in DEMO_CARDS:
            raise forms.ValidationError(_("Only the demo cards are accepted here."), code="unknown_card")
        return number

    def clean_expiry(self):
        match = re.fullmatch(r"(0[1-9]|1[0-2])/([0-9]{2})", self.cleaned_data["expiry"])
        if not match:
            raise forms.ValidationError(_("Enter the month and the year as MM/YY."), code="invalid")
        month, year = int(match[1]), 2000 + int(match[2])
        today = timezone.localdate()
        if (year, month) < (today.year, today.month):  # a card works until the end of its month
            raise forms.ValidationError(_("The card has expired."), code="expired")
        return self.cleaned_data["expiry"]

    def clean_cvc(self):
        if not re.fullmatch(r"[0-9]{3}", self.cleaned_data["cvc"]):
            raise forms.ValidationError(_("Enter the 3 digits of the CVC."), code="invalid")
        return self.cleaned_data["cvc"]


def pay_with_demo_card(order, user, card_number):
    """Pay for the order; raise ``PaymentDeclined`` or, if it does not await payment, ``OrderError``."""
    if not demo_payment_enabled() or order.stripe_session_id:
        raise OrderError(_("Demo payment is not available."))
    reason = DEMO_CARDS[card_number]
    if reason and order.status == Order.Status.NEW:
        raise PaymentDeclined(str(reason))
    change_status(order, Order.Status.PAID, user=user, note=DEMO_PAYMENT)


@sensitive_post_parameters("card_number", "expiry", "cvc")
@login_required
@require_http_methods(["GET", "POST"])
def demo_payment(request, order_id):
    """Show the card form of an unpaid order and pay for it."""
    order = get_object_or_404(Order.objects.prefetch_related("items"), pk=order_id, user=request.user)
    # A repeated click on "Pay" also ends here: the order is already paid.
    if order.status != Order.Status.NEW or not demo_payment_enabled() or order.stripe_session_id:
        return redirect("catalog:order_detail", order_id=order.pk)
    form = DemoCardForm(request.POST or None)
    if form.is_valid():
        try:
            pay_with_demo_card(order, request.user, form.cleaned_data["card_number"])
        except PaymentDeclined as error:
            form.add_error(None, str(error))
        except OrderError as error:
            order.refresh_from_db()
            if not order.paid_at:  # otherwise a parallel click was faster
                messages.error(request, str(error))
            return redirect("catalog:order_detail", order_id=order.pk)
        else:
            messages.success(request, _("The order has been paid."))
            return redirect("catalog:order_detail", order_id=order.pk)
    return render(request, "catalog/demo_payment.html", {"order": order, "form": form, "cards": [
        (re.sub(r"(\d{4})(?=\d)", r"\1 ", number), reason or _("The payment goes through"))
        for number, reason in DEMO_CARDS.items()
    ]})
