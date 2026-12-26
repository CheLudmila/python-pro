"""Sales dashboard for the owner of the shop: what is sold, when, to whom and what to order next.

Amounts are the money for books: with every discount and without the delivery, so that they can be split
by category, author or format. Orders are chosen by the same rules as in ``catalog.reports``.
"""

from datetime import date, timedelta
from decimal import Decimal

from django import forms
from django.contrib.auth.decorators import login_required, permission_required
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db.models import Case, Count, F, FloatField, OuterRef, Q, Subquery, Sum, When
from django.db.models.functions import Cast, NullIf, Round, TruncDate
from django.shortcuts import render
from django.utils import timezone
from django.utils.dates import WEEKDAYS_ABBR
from django.utils.formats import date_format
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET

from .localized import local, local_order
from .models import Author, Book, Category, Order, OrderItem, Publisher, ReturnItem, ReturnRequest
from .reports import MONEY, PeriodForm, _money

TOP = 10
RESTOCK_DAYS = 30
MAX_PERIOD_DAYS = 3660
LINE_TOTAL = F("quantity") * F("unit_price")


class DashboardForm(PeriodForm):
    category = forms.ModelChoiceField(
        Category.objects.none(), label=gettext_lazy("Category"), required=False, to_field_name="slug",
        empty_label=gettext_lazy("All categories"), widget=forms.Select(attrs={"class": "form-select"}),
    )
    publisher = forms.ModelChoiceField(
        Publisher.objects.none(), label=gettext_lazy("Publisher"), required=False,
        empty_label=gettext_lazy("All publishers"), widget=forms.Select(attrs={"class": "form-select"}),
    )
    edition = forms.ChoiceField(
        label=gettext_lazy("Format"), required=False, widget=forms.Select(attrs={"class": "form-select"}),
        choices=[
            ("", gettext_lazy("All")), ("paper", gettext_lazy("Paper books")),
            ("ebook", gettext_lazy("E-books")),
        ],
    )
    measure = forms.ChoiceField(
        choices=[("copies", gettext_lazy("Copies")), ("money", gettext_lazy("UAH"))],
        required=False, widget=forms.HiddenInput,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.order_by(local_order("name"))
        self.fields["publisher"].queryset = Publisher.objects.order_by(local_order("name"))
        for name in ("date_from", "date_to"):
            self.fields[name].validators += [
                MinValueValidator(date(2000, 1, 1)), MaxValueValidator(date(2100, 1, 1)),
            ]

    def clean(self):
        data = super().clean()
        if not self.errors and (data["date_to"] - data["date_from"]).days >= MAX_PERIOD_DAYS:
            raise forms.ValidationError(_("Choose a period of up to 10 years."))
        data["measure"] = data.get("measure") or "copies"
        return data


def _items(date_from, date_to, category=None, publisher=None, edition=""):
    """Rows of the orders paid within the period; ``net`` is what was really paid for the row."""
    items = OrderItem.objects.filter(
        order__paid_at__date__gte=date_from, order__paid_at__date__lte=date_to,
    ).exclude(order__status=Order.Status.CANCELLED).order_by()
    if category:
        items = items.filter(book__category=category)
    if publisher:
        items = items.filter(book__publisher=publisher)
    if edition:
        items = items.filter(electronic=edition == "ebook")
    order_rows = OrderItem.objects.filter(order=OuterRef("order")).order_by().values("order")
    parts = Subquery(order_rows.annotate(value=Sum("discount")).values("value"), output_field=MONEY)
    goods = Subquery(order_rows.annotate(value=Sum(LINE_TOTAL, output_field=MONEY)).values("value"), output_field=MONEY)
    # Old orders only know the discount of the whole order: it is shared in proportion to the price.
    share = Cast(
        Cast(LINE_TOTAL, FloatField()) * Cast(F("order__discount"), FloatField())
        / NullIf(Cast(goods, FloatField()), 0.0, output_field=FloatField()),
        MONEY,
    )
    return items.annotate(gap=Round(F("order__discount") - parts, 2, output_field=MONEY)).annotate(
        net=Case(
            When(gap=0, then=LINE_TOTAL - F("discount")), default=LINE_TOTAL - share, output_field=MONEY,
        ),
    )


SUMS = {"copies": Sum("quantity"), "money": Sum("net", output_field=MONEY)}


def _totals(items):
    row = items.aggregate(**SUMS, orders=Count("order", distinct=True))
    money = _money(row["money"])
    return {
        "copies": row["copies"] or 0, "money": money, "orders": row["orders"],
        "average": _money(money / row["orders"]) if row["orders"] else Decimal("0.00"),
    }


def _returned(date_from, date_to, category, publisher, edition):
    """Copies the shop has got back; e-books are never returned."""
    if edition == "ebook":
        return 0
    rows = ReturnItem.objects.filter(
        request__status=ReturnRequest.Status.RECEIVED,
        request__received_at__date__gte=date_from, request__received_at__date__lte=date_to,
    )
    if category:
        rows = rows.filter(order_item__book__category=category)
    if publisher:
        rows = rows.filter(order_item__book__publisher=publisher)
    return rows.aggregate(sum=Sum("quantity"))["sum"] or 0


def _change(now, before):
    """Percent against the previous period; None when there is nothing to compare with."""
    return round((now - before) * 100 / before) if before else None


def _ceiling(value):
    """A round number not smaller than ``value`` that makes four round steps of the axis."""
    size = Decimal(1)
    while True:
        for step in (1, 2, 3, 4, 5, 6, 8):
            if size * step * 4 >= value:
                return size * step * 4
        size *= 10


def _chart(bars, measure):
    """Heights are ready strings: a decimal comma of the Ukrainian locale would break the CSS."""
    top = _ceiling(max(bar[measure] for bar in bars))
    for bar in bars:
        bar["height"] = f"{Decimal(bar[measure]) / top * 100:.2f}"
    return {"bars": bars, "ticks": [top * step / 4 for step in (4, 3, 2, 1, 0)]}


def _start(day, grain):
    if grain == "week":
        return day - timedelta(days=day.weekday())
    if grain == "month":
        return day.replace(day=1)
    return day.replace(month=1, day=1) if grain == "year" else day


def _timeline(days, date_from, date_to, measure):
    """Sales by day, week, month or year, depending on the length of the period. Empty ones are kept."""
    length = (date_to - date_from).days + 1
    grain = "day" if length <= 31 else "week" if length <= 183 else "month" if length <= 1100 else "year"
    buckets = {}
    for offset in range(length):
        day = date_from + timedelta(days=offset)
        bucket = buckets.setdefault(_start(day, grain), {"first": day, "copies": 0, "money": Decimal("0.00")})
        bucket["last"] = day
        copies, money = days.get(day, (0, 0))
        bucket["copies"] += copies
        bucket["money"] += money
    label = {"day": "d.m", "week": "d.m", "month": "m.y", "year": "Y"}[grain]
    every = -(-len(buckets) // 6)
    for index, bucket in enumerate(buckets.values()):
        first, last = (date_format(bucket[name], "d.m.Y") for name in ("first", "last"))
        bucket["name"] = first if first == last else f"{first} – {last}"
        bucket["label"] = "" if index % every else date_format(bucket["first"], label)
    titles = {
        "day": _("Sales by day"), "week": _("Sales by week"), "month": _("Sales by month"), "year": _("Sales by year"),
    }
    return {"title": titles[grain], **_chart(list(buckets.values()), measure)}


def _weekdays(days, date_from, date_to, measure):
    """An average day, because a period rarely has the same number of Mondays and Sundays."""
    count, copies, money = [0] * 7, [0] * 7, [Decimal(0)] * 7
    for offset in range((date_to - date_from).days + 1):
        day = date_from + timedelta(days=offset)
        sold = days.get(day, (0, 0))
        count[day.weekday()] += 1
        copies[day.weekday()] += sold[0]
        money[day.weekday()] += sold[1]
    return _chart([
        {
            "name": str(WEEKDAYS_ABBR[index]), "label": str(WEEKDAYS_ABBR[index]),
            "copies": round(Decimal(copies[index]) / (count[index] or 1), 1),
            "money": _money(money[index] / (count[index] or 1)),
        }
        for index in range(7)
    ], measure)


def _ranked(rows, measure, limit=None):
    """Sort the rows and give each a bar relative to the longest one."""
    rows = sorted(rows, key=lambda row: (-row[measure], row["name"]))[:limit]
    top = max((row[measure] for row in rows), default=0)
    for row in rows:
        row["width"] = f"{Decimal(row[measure]) / top * 100:.2f}" if top else "0"
    return rows


def _grouped(items, key, model):
    """Sales by a related object, e.g. a category."""
    rows = list(items.values(group=F(key)).annotate(**SUMS))
    objects = model.objects.in_bulk([row["group"] for row in rows if row["group"]])
    return [
        {
            "object": objects.get(row["group"]),
            "name": local(objects[row["group"]], "name") if row["group"] else _("Not specified"),
            "copies": row["copies"], "money": _money(row["money"]),
        }
        for row in rows
    ]


def _books(items):
    """A book deleted from the catalog is known by the title kept in the order."""
    found = {}
    english = get_language() == "en"
    names = ("title", "title_en", "book__title", "book__title_en")
    for row in items.values("book_id", *names).annotate(**SUMS):
        title, title_en = row["book__title"] or row["title"], row["book__title_en"] or row["title_en"]
        book = found.setdefault(row["book_id"] or row["title"], {
            "pk": row["book_id"], "name": (english and title_en) or title, "copies": 0, "money": Decimal("0.00"),
        })
        book["copies"] += row["copies"]
        book["money"] += _money(row["money"])
    return list(found.values())


def _split(parts):
    """Parts of a whole for a bar of two colours."""
    whole = sum(part["value"] for part in parts)
    for part in parts:
        part["share"] = f"{Decimal(part['value']) / whole * 100:.2f}" if whole else "0"
    return {"whole": whole, "parts": parts}


def _buyers(items, date_from):
    buyers = items.values("order__user").distinct()
    count = buyers.count()
    returning = Order.objects.filter(user__in=buyers, paid_at__date__lt=date_from).exclude(
        status=Order.Status.CANCELLED,
    ).order_by().values("user").distinct().count()
    return _split([
        {"name": _("First purchase"), "value": count - returning}, {"name": _("Bought before"), "value": returning},
    ])


def _stock(items, days, category, publisher):
    """Paper books that will soon run out and those nobody has bought during the period."""
    sold = dict(items.filter(electronic=False, book__isnull=False).values_list("book").annotate(Sum("quantity")))
    books = Book.objects.order_by()
    if category:
        books = books.filter(category=category)
    if publisher:
        books = books.filter(publisher=publisher)
    ending = []
    for book in books.filter(pk__in=sold):
        left = book.stock * days // sold[book.pk]
        if left <= RESTOCK_DAYS:
            ending.append({"book": book, "sold": sold[book.pk], "days": left})
    ending.sort(key=lambda row: (row["days"], -row["sold"], row["book"].pk))
    idle = books.filter(stock__gt=0).exclude(pk__in=sold).annotate(
        frozen=Cast(F("stock") * F("price"), MONEY),
    )
    return {
        "ending": ending[:TOP],
        "ending_more": max(len(ending) - TOP, 0),
        "idle": idle.order_by("-frozen", "pk")[:TOP],
        "idle_total": idle.aggregate(count=Count("pk"), money=Sum("frozen")),
    }


def dashboard(date_from, date_to, category=None, publisher=None, edition="", measure="copies"):
    """Everything the page shows; the previous period has the same length and ends the day before."""
    chosen = {"category": category, "publisher": publisher, "edition": edition}
    length = (date_to - date_from).days + 1
    before = (date_from - timedelta(days=length), date_from - timedelta(days=1))
    items = _items(date_from, date_to, **chosen)
    totals, previous = _totals(items), _totals(_items(*before, **chosen))
    days = {
        row["day"]: (row["copies"], _money(row["money"]))
        for row in items.annotate(day=TruncDate("order__paid_at")).values("day").annotate(**SUMS)
    }
    formats = items.aggregate(
        paper=Sum("quantity" if measure == "copies" else "net", filter=Q(electronic=False)),
        ebook=Sum("quantity" if measure == "copies" else "net", filter=Q(electronic=True)),
    )
    return {
        "previous_from": before[0],
        "previous_to": before[1],
        "totals": totals,
        "tiles": [
            {"name": name, "value": totals[key], "money": key in ("money", "average"),
             "change": _change(totals[key], previous[key])}
            for key, name in [
                ("copies", _("Copies sold")), ("money", _("Revenue for books, UAH")), ("orders", _("Orders")),
                ("average", _("Average order without delivery, UAH")),
            ]
        ],
        "returned": _returned(date_from, date_to, **chosen),
        "timeline": _timeline(days, date_from, date_to, measure),
        "weekdays": _weekdays(days, date_from, date_to, measure),
        "categories": [] if category else _ranked(_grouped(items, "book__category", Category), measure),
        "books": _ranked(_books(items), measure, TOP),
        "authors": _ranked(
            _grouped(items.filter(book__authors__isnull=False), "book__authors", Author), measure, TOP,
        ),
        "formats": None if edition else _split([
            {"name": _("Paper books"), "value": formats["paper"] or 0},
            {"name": _("E-books"), "value": formats["ebook"] or 0},
        ]),
        "buyers": _buyers(items, date_from),
        "stock": None if edition == "ebook" else _stock(items, length, category, publisher),
    }


def _presets(today):
    return [
        (_("7 days"), today - timedelta(days=6)), (_("30 days"), today - timedelta(days=29)),
        (_("90 days"), today - timedelta(days=89)), (_("This month"), today.replace(day=1)),
        (_("This year"), today.replace(month=1, day=1)),
    ]


@login_required
@permission_required("catalog.view_sales_report", raise_exception=True)
@require_GET
def dashboard_view(request):
    form = DashboardForm(request.GET)
    if not form.is_valid():
        return render(request, "catalog/dashboard.html", {"form": form}, status=400)
    data = form.cleaned_data
    chosen = {
        "date_from": data["date_from"], "date_to": data["date_to"], "edition": data["edition"],
        "measure": data["measure"], "category": data["category"] and data["category"].slug,
        "publisher": data["publisher"] and data["publisher"].pk,
    }

    def link(**changes):
        query = request.GET.copy()
        query.clear()
        query.update({name: value for name, value in (chosen | changes).items() if value})
        return f"?{query.urlencode()}"

    today = timezone.localdate()
    data_shown = dashboard(**data)
    for row in data_shown["categories"]:
        row["link"] = row["object"] and link(category=row["object"].slug)
    return render(request, "catalog/dashboard.html", {
        "form": DashboardForm(initial=chosen),
        "data": data_shown,
        "measure": data["measure"],
        "period": {"date_from": data["date_from"], "date_to": data["date_to"]},
        "presets": [
            {"name": name, "link": link(date_from=start, date_to=today),
             "current": (data["date_from"], data["date_to"]) == (start, today)}
            for name, start in _presets(today)
        ],
        "measures": [
            {"name": name, "link": link(measure=value), "current": data["measure"] == value}
            for value, name in form.fields["measure"].choices
        ],
    })
