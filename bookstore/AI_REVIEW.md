# AI Code Review

Ревʼю виконано за допомогою Claude (Claude Code, модель Sonnet 5.5). Для ревʼю обрано три
найскладніші views проєкту (вони містять транзакції, зовнішній API та безпекову логіку):

1. `create_order` — оформлення замовлення (транзакція, знімок цін, лист на commit);
2. `order_pay` — створення/відновлення Stripe Checkout Session;
3. `stripe_webhook` — підтвердження оплати за подією Stripe.

Промпт для ревʼю — у [AI_PROMPTS.md](AI_PROMPTS.md). Нижче для кожного view: **оригінальний код → рекомендації AI →
що прийнято/відхилено і чому → фінальний код**. Рекомендації перевірялись вручну: прийнято лише ті, що
справді правильні для цього проєкту. Тести на зміни — `tests/test_ai_review_changes.py`.

---

## 1. `create_order`

### Оригінальний код
```python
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
```

Цей view читає книги через `Cart.__iter__` (оригінал):
```python
    def __iter__(self):
        items = self.data["items"]
        books = Book.objects.in_bulk(items)
        for book_id, quantity in items.items():
            book = books.get(int(book_id))
            yield {
                "book_id": book_id,
                "book": book,
                "quantity": quantity,
                "total": book.price * quantity if book else None,
                "available": bool(book and quantity <= book.stock),
            }
```

### Рекомендації AI

| # | Рекомендація | Рішення |
|---|---|---|
| 1 | **Гонка даних (TOCTOU).** Наявність і ціна читаються через `in_bulk` без блокування; між перевіркою `available` і `bulk_create` ціна/залишок можуть змінитися (інший покупець, редактор у адмінці). Заблокувати рядки книг `select_for_update()` усередині `atomic()`. | **Прийнято.** Додано `Cart.items(lock=True)`; `__iter__` лишився сумісним. На SQLite блокування no-op, на PostgreSQL (прод) працює. |
| 2 | Зменшувати `Book.stock` при створенні замовлення (резервування) — інакше два замовлення можуть «продати» один і той самий залишок. | **Відхилено у цій ітерації.** Це зміна бізнес-логіки (потрібні скасування/повернення залишку для неоплачених замовлень, TTL резерву) і виходить за обсяг домашки. Записано як відомий ризик. |
| 3 | Перенести лист у `on_commit` (вже зроблено) та не слати його при повторному сабміті (`created` guard — вже є). | Вже реалізовано, змін не потрібно. |
| 4 | `get_or_create(pk=cart.order_id, user=...)`: якщо `order_id` належить іншому користувачу — `IntegrityError`. | **Відхилено.** `order_id` — UUID4, згенерований у сесії; колізія практично неможлива, ускладнення не виправдане. |

### Фінальний код
```python
@login_required
@require_POST
def create_order(request):
    """POST (login required): turn the cart into an ``Order`` with price/title snapshots.

    Books are row-locked inside one transaction; the confirmation e-mail is sent on commit.
    Re-submitting the same cart is idempotent (same order id).
    """
    cart = Cart(request)
    form = CheckoutForm(request.POST)
    if not form.is_valid():
        return _render_cart(request, form)

    with transaction.atomic():
        items = list(cart.items(lock=True))  # lock books so price/stock stay consistent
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
```

```python
    def items(self, lock=False):
        """Yield cart rows; ``lock=True`` row-locks the books (use inside ``atomic()``)."""
        items = self.data["items"]
        books = (Book.objects.select_for_update() if lock else Book.objects).in_bulk(items)
        for book_id, quantity in items.items():
            book = books.get(int(book_id))
            yield {
                "book_id": book_id,
                "book": book,
                "quantity": quantity,
                "total": book.price * quantity if book else None,
                "available": bool(book and quantity <= book.stock),
            }
```

---

## 2. `order_pay`

### Оригінальний код
```python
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
```

### Рекомендації AI

| # | Рекомендація | Рішення |
|---|---|---|
| 1 | `int(item.unit_price * 100)` — `int()` на `Decimal` **обрізає** дробову частину; для цін із 2 знаками це точно, але крихко (напр. при зміні `decimal_places`). Округляти явно через `quantize`. | **Прийнято.** Додано `_to_minor_units()`, використано в `order_pay` і вебхуку (єдине місце конвертації). |
| 2 | Додати docstring з описом контрактів (редіректи, повідомлення). | **Прийнято.** |
| 3 | `idempotency_key` вже захищає від дубльованих сесій; `StripeError` ловиться та логується — гарна практика. | Без змін. |
| 4 | Не довіряти `session.url` без перевірки домену. | **Відхилено.** URL приходить від Stripe API по TLS із нашим секретним ключем; додаткова перевірка не дає захисту. |

### Фінальний код
```python
def _to_minor_units(amount):
    """Convert a UAH ``Decimal`` to kopiykas, rounding explicitly instead of truncating."""
    return int((amount * 100).quantize(Decimal("1")))
```

```python
@login_required
@require_POST
def order_pay(request, order_id):
    """POST: redirect to Stripe Checkout for an unpaid order.

    Reuses an existing Stripe session when one was already created; Stripe errors,
    expired sessions and missing API keys are reported through flash messages.
    """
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
                            "unit_amount": _to_minor_units(item.unit_price),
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
```

---

## 3. `stripe_webhook`

### Оригінальний код
```python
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
```

### Рекомендації AI

| # | Рекомендація | Рішення |
|---|---|---|
| 1 | **Мовчазні відмови.** Якщо сесія невідома або сума/валюта не збігаються, оплата тихо ігнорується, а Stripe отримує `200` — розбіжність неможливо помітити. Логувати `warning`. | **Прийнято.** Логіка винесена в `_mark_order_paid()` з `logger.warning`. Статус відповіді лишається `200` (інакше Stripe буде безкінечно ретраїти подію, яку ми свідомо не приймаємо). |
| 2 | Вкладена умова на 4 рівні й один довгий `if` — винести в функцію. | **Прийнято** (там само). |
| 3 | Обробляти `checkout.session.expired` / `payment_failed`. | **Відхилено.** Не потрібно для поточного флоу (прострочена сесія обробляється в `order_pay`). |
| 4 | Підпис, `csrf_exempt`, `require_POST`, `503` без секрету — реалізовано правильно. | Без змін. |

### Фінальний код
```python
def _mark_order_paid(session):
    """Mark the order of a paid Stripe session as paid (idempotent); log anything suspicious."""
    order = Order.objects.prefetch_related("items").filter(stripe_session_id=session.id).first()
    if order is None:
        logger.warning("Stripe webhook for unknown session %s", session.id)
    elif session.currency != "uah" or session.amount_total != _to_minor_units(order.total):
        logger.warning(
            "Stripe webhook amount mismatch for order %s: got %s %s, expected %s uah",
            order.pk, session.amount_total, session.currency, _to_minor_units(order.total),
        )
    else:
        Order.objects.filter(pk=order.pk, paid_at__isnull=True).update(paid_at=timezone.now())
```

```python
@csrf_exempt
@require_POST
def stripe_webhook(request):
    """Stripe webhook: verify the signature, then mark the matching order paid.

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
    return HttpResponse(status=200)
```

---

## Результат

- Прийнято 5 з 12 рекомендацій; відхилені — із обґрунтуванням вище.
- Тести: `pytest` — 167 passed, coverage 97% (`docs/coverage_report.txt`).
