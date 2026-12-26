from django.urls import path

from . import views

app_name = "auctions"

urlpatterns = [
    path("", views.LotListView.as_view(), name="lot_list"),
    path("<int:pk>/", views.lot_detail, name="lot_detail"),
    path("<int:pk>/bid/", views.lot_bid, name="lot_bid"),
    path("<int:pk>/buy/", views.lot_buy, name="lot_buy"),
    path("<int:pk>/decline/", views.lot_decline, name="lot_decline"),
]
