from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.permissions import AllowAny
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView, TokenVerifyView

from . import auctions, views

app_name = "api"

router = DefaultRouter()
router.register("books", views.BookViewSet, basename="book")
router.register("categories", views.CategoryViewSet, basename="category")
router.register("authors", views.AuthorViewSet, basename="author")
router.register("publishers", views.PublisherViewSet, basename="publisher")
router.register("addresses", views.AddressViewSet, basename="address")
router.register("delivery-methods", views.DeliveryMethodViewSet, basename="delivery-method")
router.register("promo-codes", views.PromoCodeViewSet, basename="promo-code")
router.register("promotions", views.PromotionViewSet, basename="promotion")
router.register("news", views.NewsViewSet, basename="news")
router.register("auctions", auctions.LotViewSet, basename="auction")
router.register("offers", views.OfferViewSet, basename="offer")
router.register("orders", views.OrderViewSet, basename="order")
router.register("refunds", views.RefundViewSet, basename="refund")
router.register("returns", views.ReturnViewSet, basename="return")
router.register("reviews", views.ReviewViewSet, basename="review")
router.register("stock-alerts", views.StockAlertViewSet, basename="stock-alert")
router.register("wishlist", views.WishlistViewSet, basename="wishlist")
router.register("cart/items", views.CartItemViewSet, basename="cart-item")
router.register("cart", views.CartViewSet, basename="cart")

urlpatterns = [
    path("schema/", SpectacularAPIView.as_view(permission_classes=[AllowAny]), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="api:schema", permission_classes=[AllowAny]),
         name="docs"),
    path("v1/token/", views.LoginView.as_view(), name="token_obtain"),
    path("v1/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("v1/token/verify/", TokenVerifyView.as_view(), name="token_verify"),
    path("v1/profile/", views.ProfileView.as_view(), name="profile"),
    path("v1/loyalty/", views.LoyaltyView.as_view(), name="loyalty"),
    path("v1/bonuses/", views.BonusView.as_view(), name="bonuses"),
    path("v1/reports/sales/", views.SalesReportView.as_view(), name="sales_report"),
    path("v1/", include(router.urls)),
]
