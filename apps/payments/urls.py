
from django.urls import path

from .views import (
    CheckoutAPIView,
    RefundListCreateAPIView,
    RefundDetailAPIView,
    RefundReviewAPIView,
    RefundReconcileAPIView,
    EventCheckoutAPIView,
    SSLCommerzSuccessCallbackAPIView,
    SSLCommerzFailCallbackAPIView,
    SSLCommerzCancelCallbackAPIView,
    SSLCommerzIPNAPIView,
)

urlpatterns = [
    path("refunds/", RefundListCreateAPIView.as_view(), name="refund-list"),
    path("refunds/<int:pk>/", RefundDetailAPIView.as_view(), name="refund-detail"),
    path("refunds/<int:pk>/review/", RefundReviewAPIView.as_view(), name="refund-review"),
    path("refunds/<int:pk>/reconcile/", RefundReconcileAPIView.as_view(), name="refund-reconcile"),

    path("checkout/", CheckoutAPIView.as_view(), name="checkout"),
    path(
        "event-checkout/",
        EventCheckoutAPIView.as_view(),
        name="event-checkout",
    ),

    path(
        "callback/success/",
        SSLCommerzSuccessCallbackAPIView.as_view(),
        name="sslcommerz-success",
    ),
    path(
        "callback/fail/",
        SSLCommerzFailCallbackAPIView.as_view(),
        name="sslcommerz-fail",
    ),
    path(
        "callback/cancel/",
        SSLCommerzCancelCallbackAPIView.as_view(),
        name="sslcommerz-cancel",
    ),
    path(
        "ipn/",
        SSLCommerzIPNAPIView.as_view(),
        name="sslcommerz-ipn",
    ),
]
