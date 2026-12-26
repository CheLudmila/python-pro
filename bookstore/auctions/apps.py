from django.apps import AppConfig
from django.db.models.signals import post_save
from django.utils.translation import gettext_lazy as _


class AuctionsConfig(AppConfig):
    name = "auctions"
    verbose_name = _("Auctions")

    def ready(self):
        from .rules import order_status_changed

        post_save.connect(
            order_status_changed, sender="catalog.OrderStatusHistory", dispatch_uid="auctions.order_status_changed",
        )
