from django.urls import path

from . import checkout, views

app_name = "catalog"

urlpatterns = [
    path("", views.BookListView.as_view(), name="book_list"),
    path("cart/", checkout.cart_detail, name="cart"),
    path("cart/add/<int:book_id>/", checkout.cart_add, name="cart_add"),
    path("cart/remove/<int:book_id>/", checkout.cart_remove, name="cart_remove"),
    path("cart/clear/", checkout.cart_clear, name="cart_clear"),
    path("cart/checkout/", checkout.create_order, name="checkout"),
    path("cart/orders/<uuid:order_id>/", checkout.order_detail, name="order_detail"),
    path("cart/orders/<uuid:order_id>/pay/", checkout.order_pay, name="order_pay"),
    path("stripe/webhook/", checkout.stripe_webhook, name="stripe_webhook"),
    path("books/add/", views.BookCreateView.as_view(), name="book_create"),
    path("books/<int:pk>/", views.BookDetailView.as_view(), name="book_detail"),
    path("books/<int:pk>/edit/", views.BookUpdateView.as_view(), name="book_update"),
    path("books/<int:pk>/delete/", views.BookDeleteView.as_view(), name="book_delete"),
]
