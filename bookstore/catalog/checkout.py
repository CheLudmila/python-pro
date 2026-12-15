import logging
from decimal import Decimal

import stripe
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .cart import Cart
from .models import Book, Order, OrderItem

logger = logging.getLogger(__name__)


class QuantityForm(forms.Form):
    quantity = forms.IntegerField(min_value=1)


class CheckoutForm(forms.Form):
    email = forms.EmailField(label=gettext_lazy("Email for confirmation"))


def _render_cart(request, form):
    items = list(Cart(request))
    return render(request, "catalog/cart.html", {
        "items": items,
        "total": sum((item["total"] for item in items if item["book"]), Decimal("0.00")),
        "can_checkout": bool(items) and all(item["available"] for item in items),
        "form": form,
    })


@require_GET
def cart_detail(request):
    return _render_cart(request, CheckoutForm(initial={"email": getattr(request.user, "email", "")}))


@require_POST
def cart_add(request, book_id):
    book = get_object_or_404(Book, pk=book_id)
    form = QuantityForm(request.POST)
    if form.is_valid():
        try:
            Cart(request).add(book, form.cleaned_data["quantity"])
        except ValueError as error:
            messages.error(request, str(error))
    else:
        messages.error(request, _("Enter a whole quantity greater than zero."))
    return redirect("catalog:cart")


@require_POST
def cart_remove(request, book_id):
    Cart(request).remove(book_id)
    return redirect("catalog:cart")


@require_POST
def cart_clear(request):
    Cart(request).clear()
    return redirect("catalog:cart")


def _send_order_email(order):
    send_mail(
        _("Order created"),
        _("Order No. %(order)s has been created. Amount due: %(total)s UAH.")
        % {"order": order.pk, "total": f"{order.total:.2f}"},
        settings.DEFAULT_FROM_EMAIL,
        [order.email],
    )


@login_required
@require_POST
def create_order(request):
    cart = Cart(request)
    form = CheckoutForm(request.POST)
    if not form.is_valid():
        return _render_cart(request, form)

    with transaction.atomic():
        items = list(cart)
        if not items or not all(item["available"] for item in items):
            messages.error(request, _("Check book availability and quantities in your cart."))
            return redirect("catalog:cart")

        order, created = Order.objects.get_or_create(
            pk=cart.order_id, user=request.user, defaults={"email": form.cleaned_data["email"]},
        )
        if created:
            OrderItem.objects.bulk_create([
                OrderItem(order=order, book=item["book"], title=item["book"].title,
                          quantity=item["quantity"], unit_price=item["book"].price)
                for item in items
            ])
            transaction.on_commit(lambda: _send_order_email(order), robust=True)

    cart.clear()
    request.session["last_book_order"] = str(order.pk)
    return redirect("catalog:order_detail", order_id=order.pk)


def _get_order(request, order_id):
    return get_object_or_404(Order.objects.prefetch_related("items"), pk=order_id, user=request.user)


@login_required
@require_GET
def order_detail(request, order_id):
    return render(request, "catalog/order.html", {"order": _get_order(request, order_id)})


@login_required
@require_POST
def order_pay(request, order_id):
    order = _get_order(request, order_id)
    if order.paid_at:
        return redirect("catalog:order_detail", order_id=order.pk)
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
                line_items=[
                    {
                        "quantity": item.quantity,
                        "price_data": {
                            "currency": "uah",
                            "unit_amount": int(item.unit_price * 100),
                            "product_data": {"name": item.title},
                        },
                    }
                    for item in order.items.all()
                ],
            )
            Order.objects.filter(pk=order.pk, stripe_session_id__isnull=True).update(
                stripe_session_id=session.id,
            )

        if session.status == "open" and session.url:
            return redirect(session.url)
        if session.status == "expired":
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
            order = Order.objects.prefetch_related("items").filter(stripe_session_id=session.id).first()
            if order is not None and session.currency == "uah" and session.amount_total == int(order.total * 100):
                Order.objects.filter(pk=order.pk, paid_at__isnull=True).update(paid_at=timezone.now())
    return HttpResponse(status=200)
