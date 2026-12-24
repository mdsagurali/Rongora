from django.contrib import admin

from .models import Order, OrderItem, ReturnRequest


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = (
        "product",
        "variant",
        "product_name",
        "variant_size",
        "quantity",
        "unit_price",
        "discount_percentage",
        "line_total",
    )


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        "order_number",
        "user",
        "status",
        "delivery_method",
        "total_amount",
        "created_at",
    )
    list_filter = ("status", "delivery_method", "created_at")
    search_fields = ("order_number", "user__email")
    readonly_fields = (
        "order_number",
        "created_at",
        "updated_at",
    )
    inlines = [OrderItemInline]


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = (
        "product_name",
        "order",
        "quantity",
        "unit_price",
        "status",
    )
    list_filter = ("status",)
    search_fields = (
        "product_name",
        "order__order_number",
    )


@admin.register(ReturnRequest)
class ReturnRequestAdmin(admin.ModelAdmin):
    list_display = (
        "order_item",
        "user",
        "status",
        "reviewed_by",
        "received_by",
        "completed_by",
        "created_at",
    )
    list_filter = ("status", "created_at")
    search_fields = (
        "user__email",
        "order_item__product_name",
        "order_item__order__order_number",
    )
    readonly_fields = (
        "order_item",
        "user",
        "reason",
        "status",
        "reviewed_by",
        "reviewed_at",
        "received_by",
        "received_at",
        "completed_by",
        "completed_at",
        "created_at",
        "updated_at",
    )
    actions = None

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False