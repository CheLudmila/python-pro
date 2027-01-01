"""Returns on the website: the buyer's request and the pages where the staff handles it."""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.views.generic import ListView

from accounts.forms import StyledFormMixin

from .localized import local
from .models import Order, Refund, ReturnRequest
from .orders import OrderError
from .pricing import CheckoutError
from .refunds import describe
from .returns import TRANSITIONS, change_return, check_returnable, create_return, return_deadline, returnable_items

Status = ReturnRequest.Status

# What the staff may do with a request and the permission it needs.
STAFF_ACTIONS = {
    "approve": (Status.APPROVED, "catalog.decide_returnrequest"),
    "reject": (Status.REJECTED, "catalog.decide_returnrequest"),
    "receive": (Status.RECEIVED, "catalog.receive_returnrequest"),
}


class ReturnForm(StyledFormMixin, forms.Form):
    """One quantity field per book of the order, named ``item_<order item id>``."""

    reason = forms.ChoiceField(label=gettext_lazy("Reason"), choices=ReturnRequest.ACCEPTED_REASONS)
    comment = forms.CharField(
        label=gettext_lazy("Comment"), max_length=1000, required=False, widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, items, **kwargs):
        super().__init__(*args, **kwargs)
        self.names = {f"item_{item.pk}": item.pk for item, _left in items}
        for item, left in items:
            self.fields[f"item_{item.pk}"] = forms.IntegerField(
                label=local(item, "title"), min_value=0, max_value=left, initial=0, required=False,
                help_text=_("You can return up to %(count)s.") % {"count": left},
                widget=forms.NumberInput(attrs={"class": "form-control"}),
            )
        self.order_fields([*self.names, "reason", "comment"])

    def quantities(self):
        return {pk: self.cleaned_data[name] or 0 for name, pk in self.names.items()}


@login_required
@require_http_methods(["GET", "POST"])
def return_create(request, order_id):
    """Show the return form of a delivered order and send the request."""
    order = get_object_or_404(Order.objects.prefetch_related("items"), pk=order_id, user=request.user)
    try:
        check_returnable(order)
        form = ReturnForm(request.POST or None, items=returnable_items(order))
        if form.is_valid():
            create_return(order, form.cleaned_data["reason"], form.quantities(), form.cleaned_data["comment"])
            messages.success(request, _("The return request has been sent."))
            return redirect("catalog:order_detail", order_id=order.pk)
    except CheckoutError as error:
        form.add_error(error.field if error.field in form.fields else None, str(error))
    except OrderError as error:
        messages.error(request, str(error))
        return redirect("catalog:order_detail", order_id=order.pk)
    return render(request, "catalog/return_form.html", {
        "order": order, "form": form, "deadline": return_deadline(order),
    })


@login_required
@require_POST
def return_cancel(request, pk):
    """POST: the buyer withdraws a request that the shop has not answered yet."""
    item = get_object_or_404(ReturnRequest, pk=pk, order__user=request.user)
    try:
        change_return(item, Status.CANCELLED)
        messages.info(request, _("The return request has been cancelled."))
    except OrderError as error:
        messages.error(request, str(error))
    return redirect("catalog:order_detail", order_id=item.order_id)


class ReturnListView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
    """Requests for the staff, the oldest unanswered ones are easy to find by the status filter."""

    permission_required = "catalog.view_returnrequest"
    template_name = "catalog/return_list.html"
    context_object_name = "returns"
    paginate_by = 20

    def get_queryset(self):
        self.status = self.request.GET.get("status", "")
        queryset = ReturnRequest.objects.select_related("order__user")
        return queryset.filter(status=self.status) if self.status in Status.values else queryset

    def get_context_data(self, **kwargs):
        return super().get_context_data(statuses=Status.choices, current_status=self.status, **kwargs)


@login_required
@permission_required("catalog.view_returnrequest", raise_exception=True)
@require_GET
def return_detail(request, pk):
    item = get_object_or_404(
        ReturnRequest.objects.select_related("order__user", "decided_by", "received_by", "payout")
        .prefetch_related("items__order_item"), pk=pk,
    )
    return render(request, "catalog/return_detail.html", {"return": item, "actions": {
        name for name, (status, permission) in STAFF_ACTIONS.items()
        if status in TRANSITIONS[item.status] and request.user.has_perm(permission)
    }})


@login_required
@require_POST
def return_change(request, pk, action):
    """POST: approve, reject (with an answer) or receive a return."""
    status, permission = STAFF_ACTIONS[action]
    if not request.user.has_perm(permission):
        raise PermissionDenied
    item = get_object_or_404(ReturnRequest, pk=pk)
    try:
        item = change_return(item, status, request.user, request.POST.get("answer", "")[:1000])
        messages.success(request, _("The return is now: %(status)s.") % {"status": item.get_status_display()})
        if refund := Refund.objects.filter(return_request=item).first():
            messages.info(request, describe(refund))
    except OrderError as error:
        messages.error(request, str(error))
    return redirect("catalog:return_detail", pk=pk)
