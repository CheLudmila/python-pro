from django.urls import path

from . import (
    async_views, checkout, community, dashboard, demo_payment, ebooks, news, offers, reports, return_views, views,
)

app_name = "catalog"

urlpatterns = [
    path("", views.BookListView.as_view(), name="book_list"),
    path("cart/", checkout.cart_detail, name="cart"),
    path("cart/add/<int:book_id>/", checkout.cart_add, name="cart_add"),
    path("cart/update/<int:book_id>/", checkout.cart_update, name="cart_update"),
    path("cart/remove/<int:book_id>/", checkout.cart_remove, name="cart_remove"),
    path("cart/clear/", checkout.cart_clear, name="cart_clear"),
    path("cart/checkout/", checkout.create_order, name="checkout"),
    path("cart/orders/<uuid:order_id>/", checkout.order_detail, name="order_detail"),
    path("cart/orders/<uuid:order_id>/pay/", checkout.order_pay, name="order_pay"),
    path("cart/orders/<uuid:order_id>/demo-payment/", demo_payment.demo_payment, name="demo_payment"),
    path("cart/orders/<uuid:order_id>/cancel/", checkout.order_cancel, name="order_cancel"),
    path("cart/orders/<uuid:order_id>/return/", return_views.return_create, name="return_create"),
    path("cart/orders/<uuid:order_id>/ebooks/<int:item_id>/", ebooks.ebook_download, name="ebook_download"),
    path("returns/", return_views.ReturnListView.as_view(), name="return_list"),
    path("returns/<int:pk>/", return_views.return_detail, name="return_detail"),
    path("returns/<int:pk>/cancel/", return_views.return_cancel, name="return_cancel"),
    *[
        path(f"returns/<int:pk>/{action}/", return_views.return_change, {"action": action}, f"return_{action}")
        for action in return_views.STAFF_ACTIONS
    ],
    path("reports/sales/", reports.sales_report_view, name="sales_report"),
    path("reports/dashboard/", dashboard.dashboard_view, name="dashboard"),
    path("stripe/webhook/", checkout.stripe_webhook, name="stripe_webhook"),
    path("api/books/", async_views.book_search_api, name="api_book_search"),
    path("api/books/<int:pk>/", async_views.book_detail_api, name="api_book_detail"),
    path("api/stats/", async_views.catalog_stats_api, name="api_catalog_stats"),
    path("api/orders/", async_views.my_orders_api, name="api_my_orders"),
    path("news/", news.NewsListView.as_view(), name="news_list"),
    path("news/<int:pk>/close/", news.news_close, name="news_close"),
    path("offers/", offers.OfferListView.as_view(), name="offer_list"),
    path("offers/<slug:slug>/", offers.OfferDetailView.as_view(), name="offer_detail"),
    path("authors/", views.AuthorListView.as_view(), name="author_list"),
    path("authors/<int:pk>/", views.AuthorDetailView.as_view(), name="author_detail"),
    path("publishers/", views.PublisherListView.as_view(), name="publisher_list"),
    path("publishers/<int:pk>/", views.PublisherDetailView.as_view(), name="publisher_detail"),
    path("books/add/", views.BookCreateView.as_view(), name="book_create"),
    path("books/<int:pk>/", views.BookDetailView.as_view(), name="book_detail"),
    path("books/files/<path:name>", ebooks.ebook_file, name="ebook_file"),
    path("books/<int:pk>/review/", community.review_save, name="review_save"),
    path("books/<int:pk>/review/delete/", community.review_delete, name="review_delete"),
    path("books/<int:pk>/wishlist/", community.wishlist_toggle, name="wishlist_toggle"),
    path("books/<int:pk>/stock-alert/", community.stock_alert_toggle, name="stock_alert"),
    path("books/<int:pk>/edit/", views.BookUpdateView.as_view(), name="book_update"),
    path("books/<int:pk>/delete/", views.BookDeleteView.as_view(), name="book_delete"),
]
