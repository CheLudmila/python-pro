"""Money goes back through Stripe automatically and never twice. Stripe itself is replaced by ``FakeStripe``."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import stripe
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework.test import APIClient

from catalog.models import Order, Refund, ReturnRequest
from catalog.orders import cancel_order
from catalog.refunds import RefundError, mark_refunded, refund_order, retry_refund, send_refund
from catalog.returns import change_return, create_return

from .factories import DeliveredOrderFactory, OrderFactory, OrderItemFactory, PaidOrderFactory, StaffFactory

pytestmark = pytest.mark.django_db
D = Decimal
Status = Refund.Status


class FakeStripe:
    """Remembers refunds like Stripe does; ``error`` is raised before a refund is made, ``lost`` after it."""

    def __init__(self):
        self.made, self.keys, self.status, self.error, self.lost = [], {}, "succeeded", None, None

    def create(self, *, idempotency_key, payment_intent, amount, metadata, api_key):
        if self.error:
            raise self.error
        if idempotency_key not in self.keys:
            refund = SimpleNamespace(
                id=f"re_{len(self.made) + 1}", status=self.status, amount=amount, metadata=metadata,
                payment_intent=payment_intent, failure_reason=None,
            )
            self.made.append(refund)
            self.keys[idempotency_key] = refund
        if self.lost:
            raise self.lost
        return self.keys[idempotency_key]

    def list(self, *, payment_intent, limit, api_key):
        return SimpleNamespace(data=[refund for refund in self.made if refund.payment_intent == payment_intent])

    def retrieve(self, refund_id, *, api_key):
        return next(refund for refund in self.made if refund.id == refund_id)


@pytest.fixture
def bank(stripe_settings):
    fake = FakeStripe()
    session = SimpleNamespace(payment_intent="pi_1", status="complete")
    with patch("stripe.checkout.Session.retrieve", return_value=session), \
            patch("stripe.Refund.create", fake.create), patch("stripe.Refund.list", fake.list), \
            patch("stripe.Refund.retrieve", fake.retrieve):
        yield fake


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    """Run a function together with what it leaves for after the commit."""
    def run(function, *args, **kwargs):
        with django_capture_on_commit_callbacks(execute=True):
            return function(*args, **kwargs)
    return run


@pytest.fixture
def order():
    order = PaidOrderFactory(stripe_session_id="cs_1", delivery_price=D("80"), discount=D("10"))
    OrderItemFactory(order=order, quantity=2, unit_price=D("50.05"), discount=D("10"))
    return order


@pytest.fixture
def manager():
    user = StaffFactory()
    user.groups.add(Group.objects.get(name="Order managers"))
    return user


def cancel(order):
    cancel_order(order, allow_paid=True)


def send_event(client, kind, refund):
    event = SimpleNamespace(type=kind, data=SimpleNamespace(object=refund))
    with patch("stripe.Webhook.construct_event", return_value=event):
        return client.post(reverse("catalog:stripe_webhook"), "{}", content_type="application/json")


# --- when and how much ----------------------------------------------------


def test_cancelled_paid_order_gives_everything_back(bank, commit, order, mailoutbox):
    commit(cancel, order)
    refund = order.refunds.get()
    assert (refund.amount, refund.status, refund.stripe_refund_id) == (D("170.10"), Status.SUCCEEDED, "re_1")
    assert [made.amount for made in bank.made] == [17010]
    assert mailoutbox[-1].subject == "Гроші повернено" and "170,10 грн" in mailoutbox[-1].body


def test_unpaid_and_free_orders_refund_nothing(bank, commit):
    unpaid, free = OrderFactory(), PaidOrderFactory(stripe_session_id="cs_2")
    commit(cancel, unpaid)
    commit(cancel, free)
    assert not Refund.objects.exists() and not bank.made


def test_parts_of_an_order_are_refunded_when_the_books_arrive(bank, commit):
    order = DeliveredOrderFactory(stripe_session_id="cs_1", delivery_price=D("80"))
    item = OrderItemFactory(order=order, quantity=2, unit_price=D("50"))
    for number in (1, 2):
        request = create_return(order, ReturnRequest.Reason.DAMAGED, {item.pk: 1})
        commit(change_return, request, ReturnRequest.Status.APPROVED)
        assert len(bank.made) == number - 1  # approval alone does not pay
        commit(change_return, request, ReturnRequest.Status.RECEIVED)
        assert (request.payout.amount, request.payout.status) == (D("50.00"), Status.SUCCEEDED)
    assert [made.amount for made in bank.made] == [5000, 5000]


def test_payment_for_a_cancelled_order_goes_back_once(bank, commit, client):
    order = OrderFactory(stripe_session_id="cs_1", status=Order.Status.CANCELLED)
    OrderItemFactory(order=order, unit_price=D("99"))
    session = SimpleNamespace(id="cs_1", payment_status="paid", currency="uah", amount_total=9900)
    for _delivery in range(2):
        commit(send_event, client, "checkout.session.completed", session)
    assert order.refunds.get().status == Status.SUCCEEDED
    assert [made.amount for made in bank.made] == [9900]


def test_demo_payment_does_not_contact_stripe(commit, settings):
    settings.STRIPE_SECRET_KEY = ""
    order = OrderItemFactory(order=PaidOrderFactory()).order
    with patch("stripe.Refund.create") as create:
        commit(cancel, order)
    create.assert_not_called()
    assert order.refunds.get().status == Status.SUCCEEDED


# --- never twice -----------------------------------------------------------


def test_repeated_calls_do_not_pay_twice(bank, commit, order, mailoutbox):
    commit(cancel, order)
    letters = len(mailoutbox)
    commit(refund_order, order)
    commit(send_refund, order.refunds.get().pk)
    commit(call_command, "send_refunds")
    assert len(bank.made) == 1 and len(mailoutbox) == letters


def test_database_refuses_a_second_refund(order):
    Refund.objects.create(order=order, amount=1)
    with pytest.raises(IntegrityError), transaction.atomic():
        Refund.objects.create(order=order, amount=1)


@pytest.mark.parametrize("key_forgotten", [False, True])
def test_lost_answer_is_repeated_without_a_second_payment(bank, commit, order, key_forgotten):
    bank.lost = stripe.APIConnectionError("timeout")
    commit(cancel, order)
    refund = order.refunds.get()
    assert (refund.status, refund.error) == (Status.PENDING, "timeout") and len(bank.made) == 1
    bank.lost = None
    if key_forgotten:  # Stripe keeps the keys for about a day
        bank.keys.clear()
    commit(call_command, "send_refunds")
    refund.refresh_from_db()
    assert (refund.status, refund.error) == (Status.SUCCEEDED, "") and len(bank.made) == 1


def test_parallel_sending_finishes_once(bank, commit, order, mailoutbox):
    """While one process waits for Stripe, another one completes the same refund."""
    cancel(order)  # the callbacks do not run: the refund waits
    refund, create, inside = order.refunds.get(), bank.create, []

    def slow_create(**kwargs):
        if not inside:
            inside.append(True)
            send_refund(refund.pk)
        return create(**kwargs)

    with patch("stripe.Refund.create", slow_create):
        commit(send_refund, refund.pk)
    assert len(bank.made) == 1 and [letter.subject for letter in mailoutbox].count("Гроші повернено") == 1


# --- failures ---------------------------------------------------------------


@pytest.mark.parametrize("error", [stripe.APIConnectionError("down"), stripe.AuthenticationError("bad key")])
def test_order_is_cancelled_even_if_stripe_is_unavailable(bank, commit, order, error):
    bank.error = error
    commit(cancel, order)
    assert order.status == Order.Status.CANCELLED
    assert order.refunds.get().status == Status.PENDING
    bank.error = None
    commit(call_command, "send_refunds")
    assert order.refunds.get().status == Status.SUCCEEDED


def test_refused_refund_waits_for_the_staff_and_can_be_retried(bank, commit, order):
    bank.error = stripe.InvalidRequestError("Insufficient funds", param=None)
    commit(cancel, order)
    refund = order.refunds.get()
    assert refund.status == Status.FAILED and "Insufficient funds" in refund.error
    bank.error, old_key = None, refund.key
    commit(call_command, "send_refunds")
    assert not bank.made  # only a person repeats a refused one
    commit(retry_refund, refund)
    refund.refresh_from_db()
    assert (refund.status, refund.error) == (Status.SUCCEEDED, "") and refund.key != old_key


def test_only_a_failed_refund_can_be_changed(bank, commit, order):
    commit(cancel, order)
    for change in (retry_refund, mark_refunded):
        with pytest.raises(RefundError):
            change(order.refunds.get())
    assert len(bank.made) == 1


# --- events -----------------------------------------------------------------


def test_bank_confirms_later(bank, commit, order, client):
    bank.status = "pending"
    commit(cancel, order)
    assert order.refunds.get().status == Status.SENT
    bank.made[0].status = "succeeded"
    assert commit(send_event, client, "refund.updated", bank.made[0]).status_code == 200
    assert order.refunds.get().status == Status.SUCCEEDED


def test_command_asks_about_a_refund_whose_event_was_lost(bank, commit, order):
    bank.status = "pending"
    commit(cancel, order)
    bank.made[0].status = "succeeded"
    commit(call_command, "send_refunds")
    assert order.refunds.get().status == Status.SUCCEEDED and len(bank.made) == 1


def test_late_event_does_not_undo_success_but_a_failure_does(bank, commit, order, client):
    commit(cancel, order)
    made = bank.made[0]
    made.status = "pending"
    commit(send_event, client, "refund.created", made)
    assert order.refunds.get().status == Status.SUCCEEDED
    made.status, made.failure_reason = "failed", "expired_or_canceled_card"
    commit(send_event, client, "refund.failed", made)
    refund = order.refunds.get()
    assert (refund.status, refund.error) == (Status.FAILED, "expired_or_canceled_card")
    commit(mark_refunded, refund)
    commit(send_event, client, "refund.failed", made)  # the same event once more
    assert order.refunds.get().status == Status.SUCCEEDED


@pytest.mark.parametrize("metadata", [None, {}, {"bookstore_refund": "not-a-key"}])
def test_refund_made_by_hand_in_stripe_is_skipped(bank, client, metadata):
    refund = SimpleNamespace(id="re_x", status="succeeded", metadata=metadata)
    assert send_event(client, "refund.updated", refund).status_code == 200


def test_metadata_of_real_stripe_objects_is_read(order, client, stripe_settings):
    refund = Refund.objects.create(order=order, amount=1)
    made = stripe.Refund.construct_from(
        {"id": "re_1", "object": "refund", "status": "succeeded", "metadata": {"bookstore_refund": str(refund.key)}},
        "key",
    )
    send_event(client, "refund.updated", made)
    refund.refresh_from_db()
    assert (refund.status, refund.stripe_refund_id) == (Status.SUCCEEDED, "re_1")


# --- pages, admin, API ------------------------------------------------------


def test_buyer_sees_the_state_but_not_the_error(client, order):
    Refund.objects.create(order=order, amount=D("170.10"), status=Status.FAILED, error="Secret detail")
    client.force_login(order.user)
    html = client.get(reverse("catalog:order_detail", args=[order.pk])).content.decode()
    assert "170,10" in html and "магазин уже цим займається" in html and "Secret detail" not in html
    api = APIClient()
    api.force_authenticate(order.user)
    data = api.get(f"/api/v1/orders/{order.pk}/").data["refunds"]
    assert [(row["amount"], row["status"], row["error"]) for row in data] == [("170.10", "failed", "")]


def test_manager_receives_books_on_the_site_and_sees_the_refund(bank, commit, client, manager):
    order = DeliveredOrderFactory(stripe_session_id="cs_1")
    item = OrderItemFactory(order=order, unit_price=D("50"))
    request = create_return(order, ReturnRequest.Reason.DAMAGED, {item.pk: 1})
    change_return(request, ReturnRequest.Status.APPROVED)
    manager.groups.add(Group.objects.get(name="Warehouse"))
    client.force_login(manager)
    # In tests the commit comes after the answer, so the message still speaks of the future.
    html = commit(client.post, reverse("catalog:return_receive", args=[request.pk]), follow=True).content.decode()
    assert "50,00 грн буде повернено автоматично" in html
    html = client.get(reverse("catalog:return_detail", args=[request.pk])).content.decode()
    assert "Гроші повернено" in html


@pytest.mark.parametrize(("action", "made"), [("retry", 1), ("mark_done", 0)])
def test_manager_settles_a_failed_refund_in_the_admin(bank, commit, client, manager, order, action, made):
    refund = Refund.objects.create(order=order, amount=5, status=Status.FAILED, error="x")
    client.force_login(manager)
    commit(client.post, reverse("admin:catalog_refund_changelist"), {
        "action": action, "_selected_action": [refund.pk],
    })
    refund.refresh_from_db()
    assert refund.status == Status.SUCCEEDED and len(bank.made) == made


@pytest.mark.parametrize("action", ["retry", "mark-refunded"])
def test_api_lets_only_managers_settle(bank, commit, manager, order, action):
    refund = Refund.objects.create(order=order, amount=5, status=Status.FAILED, error="x")
    api, url = APIClient(), f"/api/v1/refunds/{refund.pk}/{action}/"
    api.force_authenticate(order.user)
    assert api.post(url).status_code == 403
    api.force_authenticate(manager)
    assert commit(api.post, url).status_code == 200
    refund.refresh_from_db()
    assert refund.status == Status.SUCCEEDED
    assert api.post(url).status_code == 409


def test_api_shows_only_own_refunds(manager, order):
    Refund.objects.create(order=order, amount=5)
    counts = []
    for user in (order.user, PaidOrderFactory().user, manager):
        api = APIClient()
        api.force_authenticate(user)
        counts.append(api.get("/api/v1/refunds/").data["count"])
    assert counts == [1, 0, 1]
