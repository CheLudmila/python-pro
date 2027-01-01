import logging
from decimal import Decimal

import stripe
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.formats import number_format
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from accounts.forms import StyledFormMixin

from . import bonuses
from .cart import UserCart, get_cart
from .demo_payment import demo_payment_enabled
from .ebooks import PAID
from .localized import local
from .loyalty import loyalty_of
from .models import Book, DeliveryMethod, Order, OrderItem
from .orders import PAYMENT_EXPIRED, OrderError, cancel_order, change_status, register_order
from .pricing import CheckoutError, check_delivery, find_promo, make_quote
from .refunds import STRIPE_EVENTS, refund_order, stripe_refund_changed
from .returns import can_return

logger = logging.getLogger(__name__)

PROMO_NOT_USED = gettext_lazy("The promo code was not used: your prices are already better without it.")


class QuantityForm(forms.Form):
    quantity = forms.IntegerField(min_value=1)


class CheckoutForm(StyledFormMixin, forms.Form):
    email = forms.EmailField(label=gettext_lazy("Email for confirmation"))
    # What the buyer saw: a repeated submit finds its order, a changed cart is not ordered blindly.
    order_id = forms.UUIDField(required=False, widget=forms.HiddenInput)
    delivery_method = forms.ModelChoiceField(
        DeliveryMethod.objects.filter(is_active=True), label=gettext_lazy("Delivery method"), required=False,
    )
    address = forms.ModelChoiceField(None, label=gettext_lazy("Address"), required=False)
    promo_code = forms.CharField(label=gettext_lazy("Promo code"), max_length=30, required=False)
    use_bonuses = forms.BooleanField(
        required=False, widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def __init__(self, *args, user=None, needs_delivery=True, **kwargs):
        super().__init__(*args, **kwargs)
        if user is None or not needs_delivery or not self.fields["delivery_method"].queryset.exists():
            del self.fields["delivery_method"], self.fields["address"]
        else:
            self.fields["address"].queryset = user.addresses.all()
            self.fields["address"].initial = user.addresses.first()  # the default one goes first
        balance = bonuses.balance(user) if user else 0
        if balance or "use_bonuses" in self.data:  # bonuses that have just expired need an answer, not silence
            self.fields["use_bonuses"].label = _("Use bonuses: you have %(sum)s UAH") % {"sum": number_format(balance)}
            self.fields["use_bonuses"].help_text = _("They pay for up to %(percent)s%% of the books.") % {
                "percent": settings.BONUS_MAX_PERCENT,
            }
        else:
            del self.fields["use_bonuses"]

    def choices(self):
        """Arguments shared by ``quote_cart`` and ``place_order``."""
        return {name: self.cleaned_data.get(name) for name in (
            "delivery_method", "address", "promo_code", "use_bonuses",
        )}


def _to_minor_units(amount):
    """Convert a UAH ``Decimal`` to kopiykas, rounding explicitly instead of truncating."""
    return int((amount * 100).quantize(Decimal("1")))


def _mark_order_paid(session):
    """Mark the order of a paid Stripe session as paid (idempotent); log anything suspicious.

    Money that came for an order cancelled in the meantime goes straight back.
    """
    order = Order.objects.prefetch_related("items").filter(stripe_session_id=session.id).first()
    if order is None:
        logger.warning("Stripe webhook for unknown session %s", session.id)
    elif session.currency != "uah" or session.amount_total != _to_minor_units(order.total):
        logger.warning(
            "Stripe webhook amount mismatch for order %s: got %s %s, expected %s uah",
            order.pk, session.amount_total, session.currency, _to_minor_units(order.total),
        )
    elif not order.paid_at:
        try:
            change_status(order, Order.Status.PAID)
        except OrderError:
            order.refresh_from_db()
            if not order.paid_at:  # otherwise a parallel delivery of the same event was faster
                logger.warning("Payment received for order %s with status %s: refunding", order.pk, order.status)
                refund_order(order)


def _cancel_expired(order):
    """Cancel an order whose Stripe session has expired; do nothing if it is not waiting for payment."""
    try:
        change_status(order, Order.Status.CANCELLED, note=PAYMENT_EXPIRED, unchanged=True)
    except OrderError:
        logger.warning("Order %s was not cancelled after its Stripe session expired", order.pk)


def _render_cart(request, form, quote=None):
    items = list(get_cart(request))
    can_checkout = bool(items) and all(item["available"] for item in items)
    if can_checkout and quote is None and request.user.is_authenticated:
        savings = make_quote(
            _rows(items), loyalty_percent=loyalty_of(request.user).percent,
            first_order_percent=bonuses.first_order_percent(request.user),
        )
    else:
        savings = None
    return render(request, "catalog/cart.html", {
        "items": items,
        "total": sum((item["total"] for item in items if item["book"]), Decimal("0.00")),
        "can_checkout": can_checkout,
        "savings": savings,
        "form": form,
        "quote": quote,
    })


def _needs_delivery(request):
    """Only a cart of nothing but e-books does without delivery."""
    quantities = get_cart(request).quantities()
    return not quantities or not all(electronic for _book_id, electronic in quantities)


@require_GET
def cart_detail(request):
    """Show the cart with its total and, if every item is available, the checkout form."""
    initial = {}
    if request.user.is_authenticated:
        initial = {"email": request.user.email, "order_id": get_cart(request).order_id}
    return _render_cart(request, CheckoutForm(
        initial=initial, user=request.user if request.user.is_authenticated else None,
        needs_delivery=_needs_delivery(request),
    ))


def _electronic(request):
    """Every cart form may send ``format=ebook``; without it the paper book is meant."""
    return request.POST.get("format") == "ebook"


def _change_quantity(request, book_id, change, done=None):
    book = get_object_or_404(Book, pk=book_id)
    form = QuantityForm(request.POST)
    if form.is_valid():
        try:
            change(get_cart(request), book, form.cleaned_data["quantity"], _electronic(request))
            if done:
                messages.success(request, done % {"title": local(book, "title")})
        except ValueError as error:
            messages.error(request, str(error))
    else:
        messages.error(request, _("Enter a whole quantity greater than zero."))
    return redirect("catalog:cart")


@require_POST
def cart_add(request, book_id):
    """POST: add ``quantity`` copies of a book to the cart; flash an error if invalid or above stock."""
    return _change_quantity(request, book_id, lambda cart, *args: cart.add(*args),
                            _("“%(title)s” is in your cart."))


@require_POST
def cart_update(request, book_id):
    """POST: set the ``quantity`` of a book in the cart; flash an error if invalid or above stock."""
    return _change_quantity(request, book_id, lambda cart, *args: cart.set(*args))


@require_POST
def cart_remove(request, book_id):
    """POST: remove a book from the cart (no-op if it is not there)."""
    get_cart(request).remove(book_id, _electronic(request))
    return redirect("catalog:cart")


@require_POST
def cart_clear(request):
    """POST: empty the cart."""
    get_cart(request).clear()
    return redirect("catalog:cart")


def fill_order(order, rows, parts):
    """Snapshot ``(book or its Ebook, quantity)`` rows and their discounts into a new order.

    The stock is written off and the buyer gets an e-mail.

    Raises ``OrderError`` if a book has run out; the caller's transaction must roll back then.
    """
    items = []
    for (goods, quantity), part in zip(rows, parts, strict=True):
        book = goods.book if goods.electronic else goods
        items.append(OrderItem(
            order=order, book=book, title=book.title, title_en=book.title_en, quantity=quantity,
            unit_price=goods.sale_price, discount=part, electronic=goods.electronic,
            file_name=book.ebook_file.name if goods.electronic else "",
        ))
    OrderItem.objects.bulk_create(items)
    register_order(order, rows)


def _goods_total(items):
    return sum((item["total"] for item in items), Decimal("0.00"))


def _rows(items):
    return [(item["goods"], item["quantity"]) for item in items]


def _available_items(cart, lock=False):
    items = list(cart.items(lock=lock))
    if not items or not all(item["available"] for item in items):
        raise OrderError(_("Check book availability and quantities in your cart."))
    return items


def _checked_delivery(items, method, address):
    """The delivery method and the address of the order; e-books alone need neither."""
    if all(item["electronic"] for item in items):
        return None, None
    check_delivery(method, address)
    return method, address if method and method.needs_address else None


def _price(user, items, method, promo, use_bonuses, lock=False):
    balance = bonuses.balance(user, lock) if use_bonuses else Decimal("0")
    if use_bonuses and not balance:
        raise CheckoutError("use_bonuses", _("You have no bonuses now."))
    return make_quote(
        _rows(items), method, promo, loyalty_of(user).percent, bonuses.first_order_percent(user), balance,
    )


def quote_cart(user, delivery_method=None, address=None, promo_code="", use_bonuses=False):
    """What the user's cart would cost as an order; nothing is created."""
    items = _available_items(UserCart(user))
    delivery_method, address = _checked_delivery(items, delivery_method, address)
    promo = find_promo(promo_code, user, _goods_total(items)) if promo_code else None
    return _price(user, items, delivery_method, promo, use_bonuses)


def place_order(
    user, email, delivery_method=None, address=None, promo_code="", use_bonuses=False, seen_id=None, seen_goods=None,
):
    """Turn the user's cart into an order; raise ``OrderError`` and change nothing if it is impossible.

    ``seen_id`` is the ``order_id`` of the cart the buyer saw: a repeated submit returns the order
    created by the first one, and a cart changed since then is refused. So is one whose books cost
    not ``seen_goods`` any more, e.g. because a sale has ended.
    """
    with transaction.atomic():
        cart = UserCart(user)
        cart.lock()
        if seen_id:
            # Looked up under the lock: a parallel submit may have just created the order.
            order = Order.objects.filter(pk=seen_id, user=user).first()
            if order:
                return order
            if seen_id != cart.order_id:
                raise OrderError(_("Your cart has changed. Check it and create the order again."))
        items = _available_items(cart, lock=True)  # lock books so price/stock stay consistent
        delivery_method, address = _checked_delivery(items, delivery_method, address)
        goods = _goods_total(items)
        if seen_goods and seen_goods != str(goods):
            raise OrderError(_("The prices have changed. Check your cart and create the order again."))
        promo = find_promo(promo_code, user, goods, lock=True) if promo_code else None
        quote = _price(user, items, delivery_method, promo, use_bonuses, lock=True)
        order = Order.objects.create(
            pk=cart.order_id, user=user, email=email, language=get_language() or settings.LANGUAGE_CODE,
            delivery_method=delivery_method,
            delivery_price=quote.delivery, discount=quote.discount, promo_code=quote.promo,
            loyalty_percent=quote.loyalty_percent,
            first_order_discount=quote.first_order_discount, bonus_used=quote.bonus_used,
            recipient=address.recipient if address else "",
            phone=address.phone if address else "",
            delivery_address=str(address) if address else "",
        )
        fill_order(order, _rows(items), quote.parts)
        bonuses.spend(user, order, quote.bonus_used)
        cart.clear()
        if quote.total == 0:  # Stripe does not accept a zero payment
            change_status(order, Order.Status.PAID, user=user)
    return order


@login_required
@require_POST
def create_order(request):
    """POST: turn the cart into an order, or only show its cost if the ``preview`` button was pressed."""
    form = CheckoutForm(request.POST, user=request.user, needs_delivery=_needs_delivery(request))
    if not form.is_valid():
        return _render_cart(request, form)
    try:
        if "preview" in request.POST:
            quote = quote_cart(request.user, **form.choices())
            if form.cleaned_data["promo_code"] and not quote.promo:
                messages.info(request, PROMO_NOT_USED)
            return _render_cart(request, form, quote)
        order = place_order(
            request.user, form.cleaned_data["email"], seen_id=form.cleaned_data["order_id"],
            seen_goods=request.POST.get("seen_goods"), **form.choices(),
        )
        if form.cleaned_data["promo_code"] and not order.promo_code_id:
            messages.info(request, PROMO_NOT_USED)
    except CheckoutError as error:
        form.add_error(error.field if error.field in form.fields else None, str(error))
        return _render_cart(request, form)
    except OrderError as error:
        messages.error(request, str(error))
        return redirect("catalog:cart")
    return redirect("catalog:order_detail", order_id=order.pk)


def _stripe_lines(order):
    """Stripe has no negative lines, so a discounted order goes as one line with its final amount."""
    if order.discount:
        rows = [(_("Order No. %(order)s") % {"order": order.pk}, 1, order.total)]
    else:
        rows = [(item.full_title, item.quantity, item.unit_price) for item in order.items.all()]
        if order.delivery_price:
            rows.append((_("Delivery"), 1, order.delivery_price))
    return [
        {
            "quantity": quantity,
            "price_data": {
                "currency": "uah", "unit_amount": _to_minor_units(price), "product_data": {"name": name},
            },
        }
        for name, quantity, price in rows
    ]


def _get_order(request, order_id):
    """Return the current user's order or raise 404 (other users' orders are never exposed)."""
    orders = Order.objects.select_related("delivery_method", "promo_code").prefetch_related(
        "items", "history", "returns__items__order_item", "returns__payout", "refunds",
    )
    return get_object_or_404(orders, pk=order_id, user=request.user)


@login_required
@require_GET
def order_detail(request, order_id):
    """Show one of the user's orders with its items, total, status and history."""
    order = _get_order(request, order_id)
    return render(request, "catalog/order.html", {
        "order": order, "awaits_payment": order.status == Order.Status.NEW,
        "can_return": can_return(order), "can_download": order.status in PAID,
        "demo_payment": demo_payment_enabled() and not order.stripe_session_id,
    })


@login_required
@require_POST
def order_cancel(request, order_id):
    """POST: cancel the user's own unpaid order and return its books to the stock."""
    try:
        cancel_order(_get_order(request, order_id), user=request.user)
        messages.info(request, _("The order has been cancelled."))
    except OrderError as error:
        messages.error(request, str(error))
    return redirect("catalog:order_detail", order_id=order_id)


@login_required
@require_POST
def order_pay(request, order_id):
    """POST: redirect to Stripe Checkout (or, without its keys, to the demo payment) for an unpaid order.

    Reuses an existing Stripe session when one was already created; Stripe errors,
    expired sessions and missing API keys are reported through flash messages.
    """
    order = _get_order(request, order_id)
    if order.status != Order.Status.NEW:
        return redirect("catalog:order_detail", order_id=order.pk)
    if demo_payment_enabled() and not order.stripe_session_id:
        return redirect("catalog:demo_payment", order_id=order.pk)
    if not settings.STRIPE_SECRET_KEY or not settings.STRIPE_WEBHOOK_SECRET:
        messages.error(request, _("Stripe payment is not available yet."))
        return redirect("catalog:order_detail", order_id=order.pk)

    try:
        if order.stripe_session_id:
            session = stripe.checkout.Session.retrieve(
                order.stripe_session_id, api_key=settings.STRIPE_SECRET_KEY,
            )
        else:
            order_url = request.build_absolute_uri(reverse("catalog:order_detail", args=[order.pk]))
            session = stripe.checkout.Session.create(
                api_key=settings.STRIPE_SECRET_KEY,
                idempotency_key=f"bookstore-order-{order.pk}",
                mode="payment",
                payment_method_types=["card"],
                adaptive_pricing={"enabled": False},
                customer_email=order.email,
                success_url=order_url,
                cancel_url=order_url,
                line_items=_stripe_lines(order),
            )
            saved = Order.objects.filter(
                pk=order.pk, stripe_session_id__isnull=True, status=Order.Status.NEW,
            ).update(stripe_session_id=session.id)
            order.refresh_from_db()
            if not saved and order.status == Order.Status.CANCELLED:
                # Cancelled while Stripe was creating the session: nobody may pay through it.
                stripe.checkout.Session.expire(session.id, api_key=settings.STRIPE_SECRET_KEY)
                return redirect("catalog:order_detail", order_id=order.pk)

        if session.status == "open" and session.url:
            return redirect(session.url)
        if session.status == "expired":
            _cancel_expired(order)
            messages.error(request, _("The payment period has expired. Create a new order from the catalog."))
        else:
            messages.info(request, _("Stripe is processing the payment. Refresh the page in a few seconds."))
    except stripe.StripeError:
        logger.exception("Stripe Checkout failed for order %s", order.pk)
        messages.error(request, _("Could not open Stripe Checkout. Please try again."))
    return redirect("catalog:order_detail", order_id=order.pk)


@csrf_exempt
@require_POST
def stripe_webhook(request):
    """Stripe webhook: verify the signature, then update the matching order or refund.

    Returns 503 without a configured secret, 400 for a bad payload/signature, otherwise 200.
    The order is only marked paid when currency and amount match (see ``_mark_order_paid``).
    """
    if not settings.STRIPE_WEBHOOK_SECRET:
        return HttpResponse(status=503)
    try:
        event = stripe.Webhook.construct_event(
            request.body, request.headers.get("Stripe-Signature", ""), settings.STRIPE_WEBHOOK_SECRET,
        )
    except (ValueError, stripe.SignatureVerificationError):
        return HttpResponse(status=400)

    if event.type in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
        session = event.data.object
        if session.payment_status in {"paid", "no_payment_required"}:
            _mark_order_paid(session)
    elif event.type == "checkout.session.expired":
        order = Order.objects.filter(stripe_session_id=event.data.object.id, status=Order.Status.NEW).first()
        if order:
            _cancel_expired(order)
    elif event.type in STRIPE_EVENTS:
        stripe_refund_changed(event.data.object)
    return HttpResponse(status=200)
