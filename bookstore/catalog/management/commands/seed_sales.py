"""Demo sales for the dashboard and the sales report."""

import random
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from catalog.models import Book, Order, OrderItem, Refund, ReturnItem, ReturnRequest, reduced

# Nobody can log in as these buyers, and the domain cannot exist: the records are easy to tell from real ones.
PREFIX, DOMAIN = "demo_buyer_", "@demo.invalid"
BUYERS = 60
WEEKDAY_ORDERS = [2, 2, 2, 3, 4, 5, 4]


class Command(BaseCommand):
    help = (
        "Add made-up paid orders for the last months, so that the dashboard has something to show. "
        "The stock is not changed. Only for test installations; --delete removes these orders again."
    )

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=180, help="How many days back the sales begin (180).")
        parser.add_argument("--delete", action="store_true", help="Delete the made-up orders and their buyers.")

    @transaction.atomic
    def handle(self, *args, days, delete, **options):
        buyers = User.objects.filter(username__startswith=PREFIX, email__endswith=DOMAIN, last_login=None)
        if delete:
            orders = Order.objects.filter(user__in=buyers)
            count = orders.count()
            Refund.objects.filter(order__in=orders).delete()
            ReturnRequest.objects.filter(order__in=orders).delete()
            orders.delete()
            buyers.delete()
            self.stdout.write(self.style.SUCCESS(f"Demo orders deleted: {count}."))
            return
        if not 1 <= days <= 1100:
            raise CommandError("--days must be from 1 to 1100.")
        if buyers.exists():
            raise CommandError("Demo sales have already been added. Delete them first: seed_sales --delete")
        books = list(Book.objects.order_by("pk"))
        if not books:
            raise CommandError("There are no books to sell. Run seed_demo first.")
        self.stdout.write(self.style.SUCCESS(f"Demo orders added: {self.create(books, days)}."))

    def create(self, books, days):
        chance = random.Random(2026)  # the same sales every time
        users = User.objects.bulk_create(
            User(username=f"{PREFIX}{number}", email=f"{PREFIX}{number}{DOMAIN}", password="!")
            for number in range(1, BUYERS + 1)
        )
        # A few bestsellers, a long tail and some books nobody buys.
        shuffled = chance.sample(books, len(books))
        popular = shuffled[:max(len(books) * 4 // 5, 1)]
        weights = [1 / (place + 2) for place in range(len(popular))]
        now, orders, items = timezone.now(), [], []
        for ago in range(days - 1, -1, -1):
            day = now - timedelta(days=ago)
            growth = 0.6 + 0.8 * (days - ago) / days
            usual = WEEKDAY_ORDERS[timezone.localtime(day).weekday()]
            for _number in range(round(usual * growth * chance.uniform(0.4, 1.6))):
                # New buyers appear little by little.
                known = max(BUYERS * (days - ago) // days, 3)
                user = users[chance.randrange(known)]
                order = Order(
                    user=user, email=user.email, delivery_price=Decimal(chance.choice(["0", "80", "120"])),
                    paid_at=day - timedelta(minutes=chance.randrange(600)),
                    status=chance.choices(
                        [Order.Status.DELIVERED, Order.Status.CANCELLED], [95, 5],
                    )[0] if ago > 5 else Order.Status.PAID,
                )
                percent = chance.choice([0, 0, 0, 10])
                picked = chance.choices(popular, weights, k=chance.choice([1, 1, 2, 3]))
                for book in {book.pk: book for book in picked}.values():
                    electronic = book.has_ebook and chance.random() < 0.35
                    price = book.ebook_price if electronic else book.price
                    quantity = 1 if electronic else chance.choice([1, 1, 1, 2])
                    total = price * quantity
                    item = OrderItem(
                        order=order, book=book, title=book.title, title_en=book.title_en, electronic=electronic,
                        quantity=quantity, unit_price=price, discount=total - reduced(total, percent),
                    )
                    order.discount += item.discount
                    items.append(item)
                orders.append(order)
        Order.objects.bulk_create(orders)
        for order in orders:
            order.created_at = order.paid_at  # auto_now_add has set the present time
        Order.objects.bulk_update(orders, ["created_at"], batch_size=500)
        OrderItem.objects.bulk_create(items)
        self.create_returns(chance, items, now)
        return len(orders)

    def create_returns(self, chance, items, now):
        for item in items:
            received = item.order.paid_at + timedelta(days=7)
            if item.electronic or item.order.status != Order.Status.DELIVERED or received > now:
                continue
            if chance.random() > 0.03:
                continue
            if ReturnRequest.objects.filter(order=item.order).exists():
                continue
            request = ReturnRequest.objects.create(
                order=item.order, status=ReturnRequest.Status.RECEIVED, reason=ReturnRequest.Reason.DAMAGED,
                refund=item.total - item.discount, created_at=item.order.paid_at + timedelta(days=4),
                decided_at=item.order.paid_at + timedelta(days=5), received_at=received,
            )
            ReturnItem.objects.create(request=request, order_item=item, quantity=item.quantity)
