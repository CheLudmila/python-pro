from django.contrib import admin, messages
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from catalog.admin import ReadOnlyInline
from catalog.orders import OrderError

from .models import Bid, Lot, Participant
from .rules import cancel, publish


class ParticipantInline(ReadOnlyInline):
    model = Participant
    fields = ("number", "user", "best", "order", "is_out", "created_at")
    readonly_fields = fields

    @admin.display(description=_("Best bid, UAH"))
    def best(self, obj):
        return obj.best_amount


@admin.register(Lot)
class LotAdmin(admin.ModelAdmin):
    """A new lot is a draft; the actions of the list publish and cancel it."""

    list_display = ("id", "book", "status", "min_bid", "top_amount", "participant_count", "starts_at", "ends_at")
    list_filter = ("status",)
    search_fields = ("book__title", "book__title_en", "text")
    autocomplete_fields = ("book",)
    readonly_fields = ("status", "step", "offered_to", "pay_until")
    fields = (
        "status", "book", "text", "text_en", "min_bid", "step_kind", "step_value", "step",
        "entries_from", "entries_until", "starts_at", "ends_at", "offered_to", "pay_until",
    )
    inlines = (ParticipantInline,)
    actions = ("publish_lots", "cancel_lots")
    save_as = True  # an unsold lot is offered again as a copy with new dates

    def get_queryset(self, request):
        return super().get_queryset(request).with_details()

    def get_readonly_fields(self, request, obj=None):
        """Customers rely on the terms of a published lot, so only its description can be corrected."""
        if obj is None or obj.status == Lot.Status.DRAFT:
            return self.readonly_fields
        return [name for name in self.fields if name not in ("text", "text_en")]

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and (obj is None or obj.status == Lot.Status.DRAFT)

    def get_deleted_objects(self, objs, request):
        """The action of the list looks at the status too."""
        deleted, counts, missing_permissions, protected = super().get_deleted_objects(objs, request)
        protected = [*protected, *(str(lot) for lot in objs if lot.status != Lot.Status.DRAFT)]
        return deleted, counts, missing_permissions, protected

    @admin.display(description=_("Step, UAH"))
    def step(self, obj):
        return obj.step if obj.pk else "—"

    @admin.display(description=_("Highest bid, UAH"), ordering="top_amount")
    def top_amount(self, obj):
        return obj.top_amount

    @admin.display(description=_("Participants"), ordering="participant_count")
    def participant_count(self, obj):
        return obj.participant_count

    def _apply(self, request, lots, change):
        done = 0
        for lot in lots:
            try:
                change(lot)
                done += 1
            except OrderError as error:
                self.message_user(request, f"{lot.pk}: {error}", messages.ERROR)
        if done:
            self.message_user(request, gettext("Lots updated: %(count)s.") % {"count": done})

    @admin.action(description=_("Publish"), permissions=["change"])
    def publish_lots(self, request, queryset):
        self._apply(request, queryset, publish)

    @admin.action(description=_("Cancel the auction and return the book to the stock"), permissions=["change"])
    def cancel_lots(self, request, queryset):
        self._apply(request, queryset, cancel)


@admin.register(Bid)
class BidAdmin(admin.ModelAdmin):
    """The history of bids; nobody can change it."""

    list_display = ("created_at", "lot", "participant", "customer", "amount", "is_entry")
    list_filter = ("is_entry", "created_at")
    search_fields = ("participant__user__username", "participant__user__email", "participant__lot__book__title")
    list_select_related = ("participant__user", "participant__lot__book")

    @admin.display(description=_("Lot"))
    def lot(self, obj):
        return f"{obj.participant.lot_id}: {obj.participant.lot}"

    @admin.display(description=_("Customer"))
    def customer(self, obj):
        return obj.participant.user

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
