import hashlib
import hmac
import json
import time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.db import IntegrityError
from django.test import TestCase, override_settings

from .models import Book, Category


@override_settings(STRIPE_SECRET_KEY="sk_test_example", STRIPE_WEBHOOK_SECRET="whsec_example")
class CheckoutTests(TestCase):
    def setUp(self):
        self.book = Book.objects.create(
            title="Django", author="Author", price="42.50", stock=3,
            category=Category.objects.create(name="Web", slug="web"),
        )
        self.user = get_user_model().objects.create_user(
            username="reader", email="reader@example.com", password="test-password",
        )
        self.client.force_login(self.user)

    def add_book(self):
        response = self.client.post(f"/cart/add/{self.book.pk}/", {"quantity": 2})
        self.assertRedirects(response, "/cart/")

    def test_cart_is_session_based_and_removable(self):
        self.add_book()
        self.assertContains(self.client.get("/cart/"), self.book.title)
        self.client.post(f"/cart/remove/{self.book.pk}/")
        self.assertNotContains(self.client.get("/cart/"), self.book.title)

    def test_checkout_saves_price_snapshot_and_sends_email_after_commit(self):
        self.add_book()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post("/cart/checkout/", {"email": self.user.email})

        from .models import Order

        order = Order.objects.get(user=self.user)
        self.assertRedirects(response, f"/cart/orders/{order.pk}/")
        item = order.items.get()
        self.assertEqual(item.quantity, 2)
        self.assertEqual(item.unit_price, Decimal("42.50"))
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertNotContains(self.client.get("/cart/"), self.book.title)

    def test_item_insert_failure_rolls_back_order(self):
        self.add_book()
        from .models import Order, OrderItem

        with patch.object(OrderItem.objects, "bulk_create", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                self.client.post("/cart/checkout/", {"email": self.user.email})

        self.assertFalse(Order.objects.exists())
        self.assertContains(self.client.get("/cart/"), self.book.title)

    def test_stripe_uses_order_price_and_signed_webhook_records_payment_once(self):
        self.add_book()
        self.client.post("/cart/checkout/", {"email": self.user.email})
        from .models import Order

        order = Order.objects.get()
        Book.objects.filter(pk=self.book.pk).update(price=Decimal("60.00"))
        hosted_url = "https://checkout.stripe.com/c/pay/cs_test_book"
        checkout_session = SimpleNamespace(id="cs_test_book", url=hosted_url, status="open")
        with patch("stripe.checkout.Session.create", return_value=checkout_session) as create:
            response = self.client.post(f"/cart/orders/{order.pk}/pay/")

        self.assertRedirects(response, hosted_url, fetch_redirect_response=False)
        line = create.call_args.kwargs["line_items"][0]
        self.assertEqual(line["price_data"]["unit_amount"], 4250)
        self.assertEqual(line["price_data"]["currency"], "uah")
        self.assertEqual(line["quantity"], 2)

        event = {
            "object": "event",
            "type": "checkout.session.completed",
            "data": {"object": {
                "object": "checkout.session", "id": "cs_test_book", "payment_status": "paid",
                "currency": "uah", "amount_total": 8500,
            }},
        }
        payload = json.dumps(event)
        timestamp = int(time.time())
        digest = hmac.new(
            b"whsec_example", f"{timestamp}.{payload}".encode(), hashlib.sha256,
        ).hexdigest()
        signature = f"t={timestamp},v1={digest}"
        endpoint = "/stripe/webhook/"
        self.assertEqual(self.client.post(endpoint, payload, content_type="application/json").status_code, 400)
        order.refresh_from_db()
        self.assertIsNone(order.paid_at)

        for _ in range(2):
            response = self.client.post(
                endpoint, payload, content_type="application/json", HTTP_STRIPE_SIGNATURE=signature,
            )
            self.assertEqual(response.status_code, 200)
            order.refresh_from_db()
            self.assertIsNotNone(order.paid_at)
            if _ == 0:
                paid_at = order.paid_at
        self.assertEqual(order.paid_at, paid_at)
