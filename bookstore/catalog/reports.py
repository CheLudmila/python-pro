"""Sales report shared by the website, the CSV export and the API."""

import csv
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.contrib.auth.decorators import login_required, permission_required
from django.db.models import Count, DecimalField, F, Max, OuterRef, Subquery, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET

from .models import Order, OrderItem, ReturnRequest

MONEY = DecimalField(max_digits=20, decimal_places=2)
ZERO = Decimal("0.00")


def _money(value):
    return (value or ZERO).quantize(Decimal("0.01"))


def sales_report(date_from, date_to):
    """Orders paid within the period, both days included.

    Cancelled orders are left out: their money goes back to the customer. Refunds for returned books
    belong to the day the books were received, even if the order was paid in another period.
    """
    orders = Order.objects.filter(
        paid_at__date__gte=date_from, paid_at__date__lte=date_to,
    ).exclude(status=Order.Status.CANCELLED).order_by()
    line_total = F("quantity") * F("unit_price")
    order_goods = (
        OrderItem.objects.filter(order=OuterRef("pk")).order_by().values("order")
        .annotate(value=Sum(line_total, output_field=MONEY)).values("value")
    )
    priced = orders.annotate(goods=Coalesce(Subquery(order_goods, output_field=MONEY), ZERO, output_field=MONEY))
    priced = priced.annotate(revenue=F("goods") - F("discount") + F("delivery_price"))
    totals = priced.aggregate(
        count=Count("pk"), goods_sum=Sum("goods"), discount_sum=Sum("discount"),
        delivery_sum=Sum("delivery_price"), revenue_sum=Sum("revenue"),
    )
    revenue = _money(totals["revenue_sum"])
    refunds = _money(ReturnRequest.objects.filter(
        status=ReturnRequest.Status.RECEIVED, received_at__date__gte=date_from, received_at__date__lte=date_to,
    ).aggregate(sum=Sum("refund"))["sum"])
    days = (
        priced.annotate(day=TruncDate("paid_at")).values("day")
        .annotate(orders=Count("pk"), day_revenue=Sum("revenue")).order_by("day")
    )
    books = (
        OrderItem.objects.filter(order__in=orders).order_by().values("title")
        .annotate(english=Max("title_en"), sold=Sum("quantity"), amount=Sum(line_total, output_field=MONEY))
        .order_by("-sold", "-amount", "title")[:10]
    )
    return {
        "date_from": date_from,
        "date_to": date_to,
        "orders": totals["count"],
        "goods": _money(totals["goods_sum"]),
        "discount": _money(totals["discount_sum"]),
        "delivery": _money(totals["delivery_sum"]),
        "revenue": revenue,
        "refunds": refunds,
        "net_revenue": revenue - refunds,
        "average_order": _money(revenue / totals["count"]) if totals["count"] else ZERO,
        "days": [
            {"date": row["day"], "orders": row["orders"], "revenue": _money(row["day_revenue"])} for row in days
        ],
        "top_books": [
            {
                "title": (get_language() == "en" and row["english"]) or row["title"],
                "quantity": row["sold"], "amount": _money(row["amount"]),
            }
            for row in books
        ],
    }


class PeriodForm(forms.Form):
    """Both dates are optional: the default period is the last 30 days."""

    date_from = forms.DateField(
        label=gettext_lazy("From"), required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-control"}),
    )
    date_to = forms.DateField(
        label=gettext_lazy("To"), required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-control"}),
    )

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        data["date_to"] = data["date_to"] or timezone.localdate()
        data["date_from"] = data["date_from"] or data["date_to"] - timedelta(days=29)
        if data["date_from"] > data["date_to"]:
            raise forms.ValidationError(_("The start of the period must not be later than its end."))
        return data


def _csv_text(value):
    """Titles are typed by people: do not let a spreadsheet run one as a formula."""
    return f"'{value}" if value[:1] in "=+-@\t\r" else value


def _csv_response(report):
    response = HttpResponse("\ufeff", content_type="text/csv; charset=utf-8")  # the BOM is for Excel
    name = f"sales_{report['date_from']}_{report['date_to']}.csv"
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    writer = csv.writer(response, delimiter=";")
    writer.writerow([_("Date"), _("Orders"), _("Revenue, UAH")])
    writer.writerows([row["date"], row["orders"], row["revenue"]] for row in report["days"])
    writer.writerow([_("Total"), report["orders"], report["revenue"]])
    writer.writerow([_("Refunds"), "", report["refunds"]])
    writer.writerow([_("Revenue without refunds, UAH"), "", report["net_revenue"]])
    writer.writerow([])
    writer.writerow([_("Book"), _("Quantity"), _("Amount, UAH")])
    writer.writerows([_csv_text(row["title"]), row["quantity"], row["amount"]] for row in report["top_books"])
    return response


@login_required
@permission_required("catalog.view_sales_report", raise_exception=True)
@require_GET
def sales_report_view(request):
    """Sales for a period; ``?format=csv`` downloads the same numbers."""
    form = PeriodForm(request.GET)
    if not form.is_valid():
        return render(request, "catalog/sales_report.html", {"form": form}, status=400)
    period = {name: form.cleaned_data[name] for name in ("date_from", "date_to")}
    report = sales_report(**period)
    if request.GET.get("format") == "csv":
        return _csv_response(report)
    return render(request, "catalog/sales_report.html", {"form": PeriodForm(initial=period), "report": report})
