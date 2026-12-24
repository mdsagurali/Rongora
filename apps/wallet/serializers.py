from decimal import Decimal

from rest_framework import serializers

from .models import LedgerEntry, Statement, Withdrawal


class WalletBalanceSerializer(serializers.Serializer):
    total_balance = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
    )
    available_balance = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
    )
    pending_withdrawals = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
    )


class LedgerEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerEntry
        fields = (
            "id",
            "entry_type",
            "amount",
            "order_item",
            "return_request",
            "withdrawal",
            "available_at",
            "description",
            "created_at",
        )
        read_only_fields = fields


class WithdrawalSerializer(serializers.ModelSerializer):
    vendor_name = serializers.CharField(
        source="vendor.business_name",
        read_only=True,
    )

    class Meta:
        model = Withdrawal
        fields = (
            "id",
            "vendor_name",
            "amount",
            "status",
            "reviewed_by",
            "reviewed_at",
            "paid_at",
            "payout_reference",
            "rejection_reason",
            "created_at",
        )
        read_only_fields = fields


class WithdrawalCreateSerializer(serializers.Serializer):
    amount = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )


class WithdrawalReviewSerializer(serializers.Serializer):
    approve = serializers.BooleanField()
    rejection_reason = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
    )


class WithdrawalPaySerializer(serializers.Serializer):
    payout_reference = serializers.CharField(
        required=True,
        allow_blank=False,
        trim_whitespace=True,
        max_length=150,
    )


class StatementSerializer(serializers.ModelSerializer):
    vendor_name = serializers.CharField(
        source="vendor.business_name",
        read_only=True,
    )

    class Meta:
        model = Statement
        fields = (
            "id",
            "vendor_name",
            "period_start",
            "period_end",
            "opening_balance",
            "sales_earnings",
            "commission_deducted",
            "commission_reversed",
            "return_deductions",
            "withdrawals",
            "closing_balance",
            "generated_at",
        )
        read_only_fields = fields
