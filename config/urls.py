from config.views import home
from django.contrib import admin
from django.urls import path, include
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView, SpectacularRedocView

urlpatterns = [
    path("", home, name="home"),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),

    path("admin/", admin.site.urls),
    path("api/accounts/", include("apps.accounts.urls")),
    path("api/vendors/", include("apps.vendors.urls")),
    path("api/catalog/", include("apps.catalog.urls")),
    path("api/cart/", include("apps.cart.urls")),
    path("api/notifications/", include("apps.notifications.urls")),
    path("api/orders/", include("apps.orders.urls")),
    path("api/payments/", include("apps.payments.urls")),
    path("api/wallet/", include("apps.wallet.urls")),
    path("api/delivery/", include("apps.delivery.urls")),
    path("api/custom-design/", include("apps.custom_design.urls")),
    path("api/events/", include("apps.events.urls")),
    path("api/support/", include("apps.support.urls")),
    path("api/assistant/", include("apps.assistant.urls")),
    path("api/growth/", include("apps.growth.urls")),
    
]
