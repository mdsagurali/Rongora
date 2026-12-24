
from django.contrib import admin

from .models import (
    Payment,
    Refund,
    StockReservation,
    StockReservationItem,
)


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        "transaction_id",
        "user",
        "amount",
        "gateway",
        "status",
        "created_at",
    )
    list_filter = ("status", "gateway", "currency")
    search_fields = (
        "transaction_id",
        "gateway_transaction_id",
        "user__email",
    )
    readonly_fields = (
        "idempotency_key",
        "created_at",
        "updated_at",
        "validated_at",
    )


@admin.register(Refund)
class RefundAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "payment",
        "amount",
        "status",
        "refund_trans_id",
        "gateway_refund_id",
        "reviewed_by",
        "processed_at",
        "created_at",
    )
    list_filter = ("status", "gateway_status")
    search_fields = (
        "payment__transaction_id",
        "refund_trans_id",
        "gateway_refund_id",
    )
    readonly_fields = tuple(field.name for field in Refund._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StockReservation)
class StockReservationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "payment",
        "status",
        "expires_at",
        "created_at",
    )
    list_filter = ("status",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(StockReservationItem)
class StockReservationItemAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "reservation",
        "variant",
        "quantity",
        "created_at",
    )
    readonly_fields = ("created_at", "updated_at")
