import logging
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core.models import SiteSetting
from apps.orders.models import OrderItem, ReturnRequest
from apps.vendors.models import VendorProfile

from .models import LedgerEntry, Withdrawal, Statement


ZERO = Decimal("0.00")
CENT = Decimal("0.01")
STATEMENT_TIMEZONE = ZoneInfo("Asia/Dhaka")


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)



def get_wallet_settings():
    settings = SiteSetting.objects.order_by("-id").first()

    if settings is None:
        return {
            "commission_percentage": Decimal("5.00"),
            "payout_hold_hours": 36,
            "return_window_days": 7,
        }

    try:
        commission = Decimal(str(settings.commission_percentage))
    except Exception as exc:
        raise ValidationError("Invalid commission percentage.") from exc

    if not commission.is_finite() or not Decimal("0") <= commission <= Decimal("100"):
        raise ValidationError("Commission percentage must be between 0 and 100.")

    return {
        "commission_percentage": commission,
        "payout_hold_hours": settings.payout_hold_hours,
        "return_window_days": settings.return_window_days,
    }

def get_item_financial_breakdown(order_item):
    """
    Allocate order-level coupon discount using the largest remainder
    method. Allocations always sum exactly to the coupon discount.
    """
    items = list(
        OrderItem.objects.filter(
            order_id=order_item.order_id
        ).select_related("product__vendor").order_by("id")
    )

    if not items:
        raise ValidationError("Order has no items.")

    item_cents = {
        item.pk: int(money(item.line_total) * 100)
        for item in items
    }

    if any(value < 0 for value in item_cents.values()):
        raise ValidationError("Order item amounts cannot be negative.")

    subtotal_cents = sum(item_cents.values())

    if subtotal_cents <= 0:
        raise ValidationError("Order subtotal must be greater than zero.")

    coupon_discount = money(order_item.order.discount_amount)

    if coupon_discount < ZERO:
        raise ValidationError("Invalid order coupon discount.")

    discount_cents = int(coupon_discount * 100)

    if discount_cents > subtotal_cents:
        raise ValidationError("Invalid order coupon discount.")

    allocations = {}
    remainders = []

    for item in items:
        raw_share = (
            Decimal(discount_cents * item_cents[item.pk])
            / Decimal(subtotal_cents)
        )
        allocated_cents = int(raw_share)

        allocations[item.pk] = allocated_cents
        remainders.append(
            (raw_share - Decimal(allocated_cents), item.pk)
        )

    remaining_cents = discount_cents - sum(allocations.values())

    remainders.sort(key=lambda value: (-value[0], value[1]))

    for _, item_id in remainders[:remaining_cents]:
        allocations[item_id] += 1

    target = next(
        (item for item in items if item.pk == order_item.pk),
        None,
    )

    if target is None:
        raise ValidationError("Order item does not belong to this order.")

    eligible_cents = item_cents[target.pk] - allocations[target.pk]

    if eligible_cents < 0:
        raise ValidationError("Invalid discounted item amount.")

    eligible_amount = money(Decimal(eligible_cents) / 100)

    commission_rate = get_wallet_settings()["commission_percentage"]

    commission = money(
        eligible_amount * commission_rate / Decimal("100")
    )
    vendor_earning = money(eligible_amount - commission)

    return {
        "eligible_amount": eligible_amount,
        "commission": commission,
        "vendor_earning": vendor_earning,
    }

@transaction.atomic
def create_vendor_earning(*, order_item):
    """
    Post vendor earning and platform commission once an item is delivered.
    Zero-value ledger entries are never created.
    """
    vendor_id = OrderItem.objects.values_list(
        "product__vendor_id",
        flat=True,
    ).get(pk=order_item.pk)

    vendor = VendorProfile.objects.select_for_update().get(pk=vendor_id)

    locked_item = (
        OrderItem.objects.select_for_update()
        .select_related("order", "product")
        .get(pk=order_item.pk)
    )

    if locked_item.status != OrderItem.Status.DELIVERED:
        raise ValidationError("Only delivered items can generate earnings.")

    if not locked_item.delivered_at:
        raise ValidationError("Delivery timestamp is missing.")

    if vendor.application_status != VendorProfile.ApplicationStatus.APPROVED:
        raise ValidationError("Vendor is not approved.")

    breakdown = get_item_financial_breakdown(locked_item)

    existing_sale = LedgerEntry.objects.filter(
        order_item=locked_item,
        entry_type=LedgerEntry.EntryType.SALE_CREDIT,
    ).first()

    existing_commission = LedgerEntry.objects.filter(
        order_item=locked_item,
        entry_type=LedgerEntry.EntryType.COMMISSION,
    ).first()

    expects_sale = breakdown["vendor_earning"] > ZERO
    expects_commission = breakdown["commission"] > ZERO

    if existing_sale or existing_commission:
        if (
            bool(existing_sale) != expects_sale
            or bool(existing_commission) != expects_commission
        ):
            raise ValidationError(
                "Existing wallet entries are inconsistent."
            )

        return {
            "created": False,
            "sale_credit": existing_sale,
            "commission": existing_commission,
            **breakdown,
        }

    if not expects_sale and not expects_commission:
        return {
            "created": False,
            "no_earning": True,
            "sale_credit": None,
            "commission": None,
            **breakdown,
        }

    available_at = locked_item.delivered_at + timedelta(
        hours=get_wallet_settings()["payout_hold_hours"]
    )

    sale_credit = None
    commission_entry = None

    if expects_sale:
        sale_credit = LedgerEntry.objects.create(
            vendor=vendor,
            entry_type=LedgerEntry.EntryType.SALE_CREDIT,
            amount=breakdown["vendor_earning"],
            order_item=locked_item,
            available_at=available_at,
            description=f"Vendor earning for order item #{locked_item.pk}",
        )

    if expects_commission:
        commission_entry = LedgerEntry.objects.create(
            vendor=vendor,
            entry_type=LedgerEntry.EntryType.COMMISSION,
            amount=breakdown["commission"],
            order_item=locked_item,
            available_at=available_at,
            description=f"Platform commission for order item #{locked_item.pk}",
        )

    return {
        "created": True,
        "sale_credit": sale_credit,
        "commission": commission_entry,
        **breakdown,
    }


def get_vendor_balance(*, vendor, at=None):
    """Return ledger balance and withdrawable funds after reservations."""
    at = at or timezone.now()
    entries = LedgerEntry.objects.filter(vendor=vendor)

    total_credits = entries.filter(
        entry_type=LedgerEntry.EntryType.SALE_CREDIT
    ).aggregate(total=Sum("amount"))["total"] or ZERO

    return_debits = entries.filter(
        entry_type=LedgerEntry.EntryType.RETURN_DEBIT
    ).aggregate(total=Sum("amount"))["total"] or ZERO

    withdrawal_debits = entries.filter(
        entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT
    ).aggregate(total=Sum("amount"))["total"] or ZERO

    matured_credits = entries.filter(
        entry_type=LedgerEntry.EntryType.SALE_CREDIT,
        available_at__lte=at,
    ).aggregate(total=Sum("amount"))["total"] or ZERO

    reserved_withdrawals = Withdrawal.objects.filter(
        vendor=vendor,
        status__in=[
            Withdrawal.Status.PENDING,
            Withdrawal.Status.APPROVED,
        ],
    ).aggregate(total=Sum("amount"))["total"] or ZERO

    total_balance = money(
        total_credits - return_debits - withdrawal_debits
    )

    withdrawable_before_reservations = money(
        max(ZERO, min(matured_credits, total_balance))
    )

    available_balance = money(
        max(ZERO, withdrawable_before_reservations - reserved_withdrawals)
    )

    return {
        "total_balance": total_balance,
        "available_balance": available_balance,
        "pending_withdrawals": money(reserved_withdrawals),
        "withdrawable_before_reservations": withdrawable_before_reservations,
    }

@transaction.atomic
def create_withdrawal_request(*, vendor, amount):
    """
    Reserve an available amount by creating a pending withdrawal.
    """
    amount = money(amount)

    if amount <= ZERO:
        raise ValidationError("Withdrawal amount must be greater than zero.")

    locked_vendor = VendorProfile.objects.select_for_update().get(
        pk=vendor.pk
    )

    if locked_vendor.application_status != VendorProfile.ApplicationStatus.APPROVED:
        raise ValidationError("Only approved vendors can request withdrawals.")

    if locked_vendor.kyc_status != VendorProfile.KYCStatus.VERIFIED:
        raise ValidationError("Vendor KYC verification is required.")

    balance = get_vendor_balance(vendor=locked_vendor)

    if balance["available_balance"] <= ZERO:
        raise ValidationError("No withdrawable balance is available.")

    if amount > balance["available_balance"]:
        raise ValidationError(
            "Withdrawal amount exceeds the available balance."
        )

    return Withdrawal.objects.create(
        vendor=locked_vendor,
        amount=amount,
    )


@transaction.atomic
def review_withdrawal(*, withdrawal, reviewer, approve, rejection_reason=""):
    """
    Admin review only. Approval does not mean the money has been paid.
    """
    vendor_id = Withdrawal.objects.values_list(
        "vendor_id",
        flat=True,
    ).get(pk=withdrawal.pk)

    VendorProfile.objects.select_for_update().get(pk=vendor_id)

    locked_withdrawal = Withdrawal.objects.select_for_update().get(
        pk=withdrawal.pk
    )

    if locked_withdrawal.status != Withdrawal.Status.PENDING:
        raise ValidationError("Only pending withdrawals can be reviewed.")

    if (
        not reviewer.is_authenticated
        or not reviewer.is_active
        or not reviewer.is_staff
        or reviewer.role != "admin"
    ):
        raise ValidationError("Only active admin staff can review withdrawals.")

    locked_withdrawal.reviewed_by = reviewer
    locked_withdrawal.reviewed_at = timezone.now()

    if approve:
        locked_withdrawal.status = Withdrawal.Status.APPROVED
        locked_withdrawal.rejection_reason = ""
    else:
        if not rejection_reason.strip():
            raise ValidationError(
                "A rejection reason is required."
            )

        locked_withdrawal.status = Withdrawal.Status.REJECTED
        locked_withdrawal.rejection_reason = rejection_reason.strip()

    locked_withdrawal.save(
        update_fields=[
            "status",
            "reviewed_by",
            "reviewed_at",
            "rejection_reason",
            "updated_at",
        ]
    )

    return locked_withdrawal


@transaction.atomic
def mark_withdrawal_paid(*, withdrawal, reviewer, payout_reference=""):
    """Record an approved payout and create its immutable ledger debit."""
    vendor_id = Withdrawal.objects.values_list(
        "vendor_id", flat=True
    ).get(pk=withdrawal.pk)

    vendor = VendorProfile.objects.select_for_update().get(pk=vendor_id)

    locked_withdrawal = Withdrawal.objects.select_for_update().get(
        pk=withdrawal.pk
    )

    if (
        not reviewer.is_authenticated
        or not reviewer.is_active
        or not reviewer.is_staff
        or reviewer.role != "admin"
    ):
        raise ValidationError("Only active admin staff can mark withdrawals as paid.")

    if locked_withdrawal.status != Withdrawal.Status.APPROVED:
        raise ValidationError("Only approved withdrawals can be paid.")

    payout_reference = (payout_reference or "").strip()
    if not payout_reference:
        raise ValidationError(
            "A payout transaction reference is required before marking a withdrawal as paid."
        )

    if len(payout_reference) > 150:
        raise ValidationError("Payout reference cannot exceed 150 characters.")

    balance = get_vendor_balance(vendor=vendor)

    # All pending and approved withdrawals must remain fully covered.
    if (
        balance["withdrawable_before_reservations"]
        < balance["pending_withdrawals"]
    ):
        raise ValidationError(
            "Available funds are no longer sufficient for all reserved payouts."
        )

    LedgerEntry.objects.create(
        vendor=vendor,
        entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
        amount=locked_withdrawal.amount,
        withdrawal=locked_withdrawal,
        description=f"Paid withdrawal #{locked_withdrawal.pk}",
    )

    locked_withdrawal.status = Withdrawal.Status.PAID
    locked_withdrawal.reviewed_by = reviewer
    locked_withdrawal.paid_at = timezone.now()
    locked_withdrawal.payout_reference = payout_reference.strip()

    locked_withdrawal.save(
        update_fields=[
            "status",
            "reviewed_by",
            "paid_at",
            "payout_reference",
            "updated_at",
        ]
    )

    return locked_withdrawal

@transaction.atomic
def reverse_vendor_earning(*, return_request):
    """
    Reverse vendor earning and platform commission only after a return
    has been received, inspected, and completed.
    Handles 0% and 100% commission configurations idempotently.
    """
    vendor_id = ReturnRequest.objects.values_list(
        "order_item__product__vendor_id",
        flat=True,
    ).get(pk=return_request.pk)

    vendor = VendorProfile.objects.select_for_update().get(pk=vendor_id)

    locked_return = (
        ReturnRequest.objects.select_for_update()
        .select_related(
            "order_item",
            "order_item__order",
            "order_item__product",
        )
        .get(pk=return_request.pk)
    )

    if locked_return.status != ReturnRequest.Status.COMPLETED:
        raise ValidationError(
            "Vendor earning can only be reversed for completed returns."
        )

    order_item = locked_return.order_item

    sale_credit = LedgerEntry.objects.filter(
        order_item=order_item,
        entry_type=LedgerEntry.EntryType.SALE_CREDIT,
    ).first()

    commission_entry = LedgerEntry.objects.filter(
        order_item=order_item,
        entry_type=LedgerEntry.EntryType.COMMISSION,
    ).first()

    existing_debit = LedgerEntry.objects.filter(
        return_request=locked_return,
        entry_type=LedgerEntry.EntryType.RETURN_DEBIT,
    ).first()

    existing_commission_reversal = LedgerEntry.objects.filter(
        return_request=locked_return,
        entry_type=LedgerEntry.EntryType.COMMISSION_REVERSAL,
    ).first()

    breakdown = get_item_financial_breakdown(order_item)


    expected_sale = breakdown["vendor_earning"]
    expected_commission = breakdown["commission"]

    if (
        bool(sale_credit) != (expected_sale > ZERO)
        or bool(commission_entry) != (expected_commission > ZERO)
    ):
        raise ValidationError(
            "Vendor earning ledger entries are incomplete or inconsistent."
        )

    if (
        sale_credit is not None
        and money(sale_credit.amount) != expected_sale
    ):
        raise ValidationError(
            "Vendor sale credit does not match the expected earning."
        )

    if (
        commission_entry is not None
        and money(commission_entry.amount) != expected_commission
    ):
        raise ValidationError(
            "Commission entry does not match the expected commission."
        )

    if existing_debit or existing_commission_reversal:
        if (
            bool(existing_debit) != bool(sale_credit)
            or bool(existing_commission_reversal) != bool(commission_entry)
        ):
            raise ValidationError(
                "Existing return reversal entries are inconsistent."
            )

        if (
            existing_debit is not None
            and money(existing_debit.amount) != expected_sale
        ):
            raise ValidationError(
                "Existing return debit amount is inconsistent."
            )

        if (
            existing_commission_reversal is not None
            and money(existing_commission_reversal.amount)
            != expected_commission
        ):
            raise ValidationError(
                "Existing commission reversal amount is inconsistent."
            )

        return {
            "created": False,
            "return_debit": existing_debit,
            "commission_reversal": existing_commission_reversal,
        }

    if sale_credit is None and commission_entry is None:
        return {
            "created": False,
            "no_earning": True,
            "return_debit": None,
            "commission_reversal": None,
        }

    return_debit = None
    commission_reversal = None

    if sale_credit:
        return_debit = LedgerEntry.objects.create(
            vendor=vendor,
            entry_type=LedgerEntry.EntryType.RETURN_DEBIT,
            amount=sale_credit.amount,
            order_item=order_item,
            return_request=locked_return,
            description=f"Vendor earning reversal for return #{locked_return.pk}",
        )

    if commission_entry:
        commission_reversal = LedgerEntry.objects.create(
            vendor=vendor,
            entry_type=LedgerEntry.EntryType.COMMISSION_REVERSAL,
            amount=commission_entry.amount,
            order_item=order_item,
            return_request=locked_return,
            description=f"Commission reversal for return #{locked_return.pk}",
        )

    return {
        "created": True,
        "return_debit": return_debit,
        "commission_reversal": commission_reversal,
    }

@transaction.atomic
def generate_vendor_statement(*, vendor, period_start, period_end):
    """
    Generate an immutable financial statement for one vendor.

    sales_earnings represents gross eligible product sales:
    vendor credits + platform commission.

    commission_deducted is gross platform commission.
    commission_reversed separately reports commission returned after
    approved returns. It does not change the vendor wallet balance.
    """
    if period_start > period_end:
        raise ValidationError("Invalid statement period.")

    locked_vendor = VendorProfile.objects.select_for_update().get(
        pk=vendor.pk
    )

    existing = Statement.objects.filter(
        vendor=locked_vendor,
        period_start=period_start,
        period_end=period_end,
    ).first()

    if existing:
        return {
            "created": False,
            "statement": existing,
        }

    # Statement dates follow Bangladesh calendar time, not UTC dates.
    # Use an inclusive local start and exclusive next-day boundary.
    period_start_at = datetime.combine(
        period_start,
        time.min,
        tzinfo=STATEMENT_TIMEZONE,
    )
    period_end_exclusive = datetime.combine(
        period_end + timedelta(days=1),
        time.min,
        tzinfo=STATEMENT_TIMEZONE,
    )

    entries = LedgerEntry.objects.filter(vendor=locked_vendor)

    previous_entries = entries.filter(
        created_at__lt=period_start_at,
    )

    period_entries = entries.filter(
        created_at__gte=period_start_at,
        created_at__lt=period_end_exclusive,
    )

    def total(queryset, entry_type):
        return queryset.filter(
            entry_type=entry_type,
        ).aggregate(amount=Sum("amount"))["amount"] or ZERO

    opening_balance = money(
        total(previous_entries, LedgerEntry.EntryType.SALE_CREDIT)
        - total(previous_entries, LedgerEntry.EntryType.RETURN_DEBIT)
        - total(previous_entries, LedgerEntry.EntryType.WITHDRAWAL_DEBIT)
    )

    vendor_credits = total(
        period_entries,
        LedgerEntry.EntryType.SALE_CREDIT,
    )

    gross_commission = total(
        period_entries,
        LedgerEntry.EntryType.COMMISSION,
    )

    commission_reversed = total(
        period_entries,
        LedgerEntry.EntryType.COMMISSION_REVERSAL,
    )

    sales_earnings = money(vendor_credits + gross_commission)

    return_deductions = money(
        total(period_entries, LedgerEntry.EntryType.RETURN_DEBIT)
    )

    withdrawals = money(
        total(period_entries, LedgerEntry.EntryType.WITHDRAWAL_DEBIT)
    )

    closing_balance = money(
        opening_balance
        + vendor_credits
        - return_deductions
        - withdrawals
    )

    statement = Statement.objects.create(
        vendor=locked_vendor,
        period_start=period_start,
        period_end=period_end,
        opening_balance=opening_balance,
        sales_earnings=sales_earnings,
        commission_deducted=money(gross_commission),
        commission_reversed=money(commission_reversed),
        return_deductions=return_deductions,
        withdrawals=withdrawals,
        closing_balance=closing_balance,
    )

    return {
        "created": True,
        "statement": statement,
    }


# Monthly vendor statement orchestration.
logger = logging.getLogger(__name__)

def get_previous_statement_period(reference_date=None):
    """
    Return the previous calendar month's inclusive date range.

    The default reference date uses Bangladesh local time, independently
    of Django's UTC timezone configuration.
    """
    if reference_date is None:
        reference_date = timezone.now().astimezone(
            STATEMENT_TIMEZONE
        ).date()

    if not isinstance(reference_date, date):
        raise ValueError("reference_date must be a date.")

    current_month_start = reference_date.replace(day=1)
    period_end = current_month_start - timedelta(days=1)
    period_start = period_end.replace(day=1)

    return period_start, period_end


def generate_vendor_statements_for_period(
    *,
    period_start,
    period_end,
    dry_run=False,
):
    """
    Generate statements for every approved and KYC-verified vendor.

    Each vendor is processed independently. A failure for one vendor
    does not roll back statements already generated for other vendors.
    """
    if period_start > period_end:
        raise ValueError("Invalid statement period.")

    vendors = VendorProfile.objects.filter(
        application_status=VendorProfile.ApplicationStatus.APPROVED,
        kyc_status=VendorProfile.KYCStatus.VERIFIED,
    ).order_by("pk")

    result = {
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "eligible": vendors.count(),
        "created": 0,
        "existing": 0,
        "failed": 0,
        "dry_run": bool(dry_run),
        "errors": [],
    }

    if dry_run:
        return result

    for vendor in vendors.iterator():
        try:
            statement_result = generate_vendor_statement(
                vendor=vendor,
                period_start=period_start,
                period_end=period_end,
            )

            if statement_result["created"]:
                result["created"] += 1
            else:
                result["existing"] += 1

        except Exception as exc:
            result["failed"] += 1
            result["errors"].append({
                "vendor_id": vendor.pk,
                "business_name": vendor.business_name,
                "error": str(exc),
            })
            logger.exception(
                "Monthly statement generation failed for vendor_id=%s",
                vendor.pk,
            )

    return result
