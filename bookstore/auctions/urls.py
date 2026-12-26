from django.urls import path

from . import views

app_name = "auctions"

urlpatterns = [
    path("", views.LotListView.as_view(), name="lot_list"),
    path("my/", views.MyAuctionsView.as_view(), name="my_bids"),
    path("plan/", views.LotPlanView.as_view(), name="lot_plan"),
    path("plan/add/", views.LotCreateView.as_view(), name="lot_create"),
    path("<int:pk>/edit/", views.LotUpdateView.as_view(), name="lot_update"),
    path("<int:pk>/publish/", views.lot_publish, name="lot_publish"),
    path("<int:pk>/cancel/", views.lot_cancel, name="lot_cancel"),
    path("<int:pk>/", views.lot_detail, name="lot_detail"),
    path("<int:pk>/bid/", views.lot_bid, name="lot_bid"),
    path("<int:pk>/buy/", views.lot_buy, name="lot_buy"),
    path("<int:pk>/decline/", views.lot_decline, name="lot_decline"),
]
