import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from apps.core.models import BaseModel
from apps.orders.models import Order, ReturnRequest


class Payment(BaseModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SUCCESS = "success", "Success"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        REVIEW_REQUIRED = "review_required", "Review Required"

    class Gateway(models.TextChoices):
        SSLCOMMERZ = "sslcommerz", "SSLCommerz"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="payments",
    )
    order = models.OneToOneField(
        Order,
        on_delete=models.PROTECT,
        related_name="payment",
        null=True,
        blank=True,
    )
    gateway = models.CharField(
        max_length=20,
        choices=Gateway.choices,
        default=Gateway.SSLCOMMERZ,
    )
    idempotency_key = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )
    transaction_id = models.CharField(
        max_length=100,
        unique=True,
    )
    gateway_transaction_id = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True,
    )

    gateway_validation_id = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True,
    )

    gateway_session_key = models.CharField(
        max_length=100,
        blank=True,
        default="",
    )

    gateway_page_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
    )

    session_created_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    session_creation_started_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
    )
    currency = models.CharField(
        max_length=3,
        default="BDT",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    validated_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    risk_level = models.CharField(
    max_length=10,
    blank=True,
    default="",
    )

    risk_reviewed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    review_reason = models.CharField(
        max_length=100,
        blank=True,
        default="",
    )

    checkout_data = models.JSONField(default=dict)

    expires_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    def __str__(self):
        return f"{self.transaction_id} - {self.status}"


class Refund(BaseModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name="refunds",
    )
    return_request = models.ForeignKey(
        ReturnRequest,
        on_delete=models.PROTECT,
        related_name="refunds",
        null=True,
        blank=True,
    )
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    reason = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    refund_trans_id = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )
    gateway_status = models.CharField(
        max_length=50,
        blank=True,
        default="",
    )
    failure_reason = models.TextField(
        blank=True,
        default="",
    )
    processed_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="reviewed_refunds",
        null=True,
        blank=True,
    )
    reviewed_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    gateway_refund_id = models.CharField(
        max_length=100,
        blank=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["return_request"],
                condition=models.Q(return_request__isnull=False),
                name="unique_refund_per_return_request",
            ),
        ]

    def __str__(self):
        return f"Refund #{self.pk} - {self.status}"


class StockReservation(BaseModel):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        RELEASED = "released", "Released"
        CONSUMED = "consumed", "Consumed"

    payment = models.OneToOneField(
        Payment,
        on_delete=models.PROTECT,
        related_name="stock_reservation",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    expires_at = models.DateTimeField()

    def __str__(self):
        return f"Reservation #{self.pk} - {self.status}"



class StockReservationItem(BaseModel):
    reservation = models.ForeignKey(
        StockReservation,
        on_delete=models.CASCADE,
        related_name="items",
    )
    variant = models.ForeignKey(
        "catalog.Variant",
        on_delete=models.PROTECT,
        related_name="stock_reservations",
    )
    quantity = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["reservation", "variant"],
                name="unique_reservation_variant",
            ),
        ]

    def __str__(self):
        return f"{self.variant} x {self.quantity}"
