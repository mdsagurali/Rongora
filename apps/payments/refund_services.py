
import logging
import uuid
from decimal import Decimal, InvalidOperation

import requests

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.models import User
from apps.orders.models import Order, OrderItem, ReturnRequest
from apps.wallet.services import get_item_financial_breakdown

from .models import Payment, Refund


logger = logging.getLogger(__name__)


RESERVED_REFUND_STATUSES = (
    Refund.Status.PENDING,
    Refund.Status.APPROVED,
    Refund.Status.PROCESSING,
    Refund.Status.COMPLETED,
)


def _is_admin(user):
    return bool(
        user
        and user.is_authenticated
        and user.is_active
        and user.is_staff
        and user.role == User.Role.ADMIN
    )


def _require_admin(user):
    if not _is_admin(user):
        raise PermissionDenied(
            "Only active administrators can manage refunds."
        )


def _money(value):
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Invalid monetary amount.")

    if not amount.is_finite():
        raise ValidationError("Invalid monetary amount.")

    return amount


def _get_refundable_amount(order_item):
    breakdown = get_item_financial_breakdown(order_item)
    amount = _money(breakdown["eligible_amount"])

    if amount <= Decimal("0.00"):
        raise ValidationError(
            "This order item has no refundable amount."
        )

    return amount


def _gateway_url():
    if settings.SSLCOMMERZ_IS_SANDBOX:
        return (
            "https://sandbox.sslcommerz.com/"
            "validator/api/merchantTransIDvalidationAPI.php"
        )

    return (
        "https://securepay.sslcommerz.com/"
        "validator/api/merchantTransIDvalidationAPI.php"
    )


def _gateway_credentials():
    store_id = settings.SSLCOMMERZ_STORE_ID
    password = settings.SSLCOMMERZ_STORE_PASSWORD

    if not store_id or not password:
        raise ValidationError(
            "SSLCommerz credentials are not configured."
        )

    return store_id, password


def _gateway_refund_transaction_id(refund):
    # SSLCommerz accepts a maximum of 30 characters.
    # UUID hex is deterministic, so retries use the same ID.
    return refund.refund_trans_id.hex[:30]


def _gateway_get(params):
    try:
        response = requests.get(
            _gateway_url(),
            params=params,
            timeout=settings.SSLCOMMERZ_TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()

    except (requests.RequestException, ValueError):
        return None

    if not isinstance(data, dict):
        return None

    if data.get("APIConnect") != "DONE":
        return None

    return data


@transaction.atomic
def create_refund_request(*, user, return_request_id):
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied(
            "An active authenticated account is required."
        )

    if user.role != User.Role.CUSTOMER:
        raise PermissionDenied(
            "Only customers can request refunds."
        )

    return_ref = (
        ReturnRequest.objects
        .select_related("order_item")
        .filter(pk=return_request_id, user=user)
        .first()
    )

    if return_ref is None:
        raise ValidationError("Return request not found.")

    # The return must already be completed and its vendor
    # earning reversal must have been completed.
    if return_ref.status != ReturnRequest.Status.COMPLETED:
        raise ValidationError(
            "Refunds are available only for completed returns."
        )

    order_id = return_ref.order_item.order_id

    # Payment row is the serialization lock for all refunds
    # against the same order/payment.
    payment = (
        Payment.objects.select_for_update()
        .filter(order_id=order_id)
        .first()
    )

    if payment is None:
        raise ValidationError(
            "No payment is linked to this order."
        )

    if payment.user_id != user.pk:
        raise PermissionDenied("Payment ownership mismatch.")

    if payment.status != Payment.Status.SUCCESS:
        raise ValidationError(
            "Only successful payments can be refunded."
        )

    if payment.gateway != Payment.Gateway.SSLCOMMERZ:
        raise ValidationError("Unsupported refund gateway.")

    if not payment.gateway_transaction_id:
        raise ValidationError(
            "Gateway bank transaction ID is unavailable."
        )

    if Refund.objects.filter(return_request=return_ref).exists():
        raise ValidationError(
            "A refund record already exists for this return."
        )

    amount = _get_refundable_amount(return_ref.order_item)

    existing_total = (
        Refund.objects.filter(
            payment=payment,
            status__in=RESERVED_REFUND_STATUSES,
        ).aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )

    existing_total = _money(existing_total)
    refundable_balance = _money(payment.amount - existing_total)

    if amount > refundable_balance:
        raise ValidationError(
            "Refund amount exceeds the remaining refundable payment balance."
        )

    return Refund.objects.create(
        payment=payment,
        return_request=return_ref,
        amount=amount,
        reason=return_ref.reason[:5000],
    )


def _initiate_gateway_refund(refund_id):
    refund = (
        Refund.objects
        .select_related("payment")
        .get(pk=refund_id)
    )

    payment = refund.payment

    if not payment.gateway_transaction_id:
        raise ValidationError(
            "Gateway bank transaction ID is unavailable."
        )

    try:
        store_id, password = _gateway_credentials()
    except ValidationError as exc:
        Refund.objects.filter(pk=refund_id).update(
            gateway_status="configuration_error",
            failure_reason=str(exc.detail)[:5000],
            updated_at=timezone.now(),
        )
        return {
            "status": Refund.Status.PROCESSING,
            "gateway_status": "configuration_error",
            "detail": "Gateway configuration requires administrator attention.",
        }

    params = {
        "bank_tran_id": payment.gateway_transaction_id,
        "refund_trans_id": _gateway_refund_transaction_id(refund),
        "refund_amount": str(_money(refund.amount)),
        "refund_remarks": refund.reason[:255],
        "refe_id": str(refund.pk),
        "store_id": store_id,
        "store_passwd": password,
        "format": "json",
        "v": 1,
    }

    data = _gateway_get(params)

    if data is None:
        # Unknown result: persist uncertainty and never create a new ID.
        Refund.objects.filter(pk=refund_id).update(
            gateway_status="unknown",
            failure_reason=(
                "Gateway response is unknown. Reconciliation is required."
            ),
            updated_at=timezone.now(),
        )
        return {
            "status": Refund.Status.PROCESSING,
            "gateway_status": "unknown",
            "detail": (
                "Gateway response is unknown. Reconciliation "
                "is required before any new refund attempt."
            ),
        }

    # Reject responses that identify a different bank transaction.
    returned_bank_id = data.get("bank_tran_id")
    returned_transaction_id = data.get("trans_id")
    returned_refund_trans_id = data.get("refund_trans_id")

    if (
        returned_bank_id
        and str(returned_bank_id) != str(payment.gateway_transaction_id)
    ) or (
        returned_transaction_id
        and str(returned_transaction_id) != str(payment.transaction_id)
    ) or (
        returned_refund_trans_id
        and str(returned_refund_trans_id)
        != _gateway_refund_transaction_id(refund)
    ):
        Refund.objects.filter(pk=refund_id).update(
            gateway_status="invalid_response",
            failure_reason="Gateway transaction reference mismatch.",
            updated_at=timezone.now(),
        )
        return {
            "status": Refund.Status.PROCESSING,
            "gateway_status": "invalid_response",
            "detail": "Gateway transaction reference mismatch.",
        }

    gateway_status = str(data.get("status", "")).lower()
    refund_ref_id = data.get("refund_ref_id")

    if refund_ref_id:
        refund_ref_id = str(refund_ref_id)

    if gateway_status in {"success", "processing"}:
        if not returned_bank_id or not refund_ref_id:
            Refund.objects.filter(pk=refund_id).update(
                gateway_status="invalid_response",
                failure_reason=(
                    "Gateway initiation response omitted required transaction references."
                ),
                updated_at=timezone.now(),
            )
            return {
                "status": Refund.Status.PROCESSING,
                "gateway_status": "invalid_response",
                "detail": "Gateway initiation response is missing required references.",
            }

        Refund.objects.filter(pk=refund_id).update(
            gateway_refund_id=refund_ref_id,
            gateway_status=gateway_status,
            failure_reason="",
            updated_at=timezone.now(),
        )

        return {
            "status": Refund.Status.PROCESSING,
            "gateway_status": gateway_status,
            "gateway_refund_id": refund_ref_id,
        }

    if gateway_status == "failed":
        reason = str(
            data.get("errorReason") or "Gateway rejected refund."
        )[:5000]

        Refund.objects.filter(pk=refund_id).update(
            status=Refund.Status.FAILED,
            gateway_status="failed",
            failure_reason=reason,
            processed_at=timezone.now(),
            updated_at=timezone.now(),
        )

        return {
            "status": Refund.Status.FAILED,
            "gateway_status": "failed",
            "detail": reason,
        }

    # Unexpected responses remain PROCESSING. A manual review
    # is safer than assuming the gateway did not initiate it.
    Refund.objects.filter(pk=refund_id).update(
        gateway_status=gateway_status or "unknown",
        failure_reason=str(data.get("errorReason") or "")[:5000],
        updated_at=timezone.now(),
    )

    return {
        "status": Refund.Status.PROCESSING,
        "gateway_status": gateway_status or "unknown",
        "detail": "Gateway response requires reconciliation.",
    }


def _run_refund_initiation_after_commit(refund_id):
    """
    Run gateway initiation after the approval transaction commits.

    An unexpected exception must not turn a committed approval into an
    unhandled API error or trigger a blind second initiation. If the
    gateway reference is missing, require manual reconciliation.
    """
    try:
        return _initiate_gateway_refund(refund_id)
    except Exception:
        logger.exception(
            "Unexpected refund initiation callback failure; refund_id=%s",
            refund_id,
        )

        try:
            refund = Refund.objects.filter(pk=refund_id).first()

            if refund and refund.status == Refund.Status.PROCESSING:
                if not refund.gateway_refund_id:
                    Refund.objects.filter(
                        pk=refund_id,
                        status=Refund.Status.PROCESSING,
                        gateway_refund_id="",
                    ).update(
                        gateway_status="manual_review_required",
                        failure_reason=(
                            "Refund initiation callback failed unexpectedly. "
                            "Verify the transaction directly with SSLCommerz "
                            "before attempting any further action."
                        ),
                        updated_at=timezone.now(),
                    )
                else:
                    Refund.objects.filter(
                        pk=refund_id,
                        status=Refund.Status.PROCESSING,
                    ).update(
                        failure_reason=(
                            "An unexpected callback error occurred after a "
                            "gateway refund reference was recorded. Reconcile "
                            "the existing gateway reference."
                        ),
                        updated_at=timezone.now(),
                    )
        except Exception:
            logger.exception(
                "Could not persist refund callback failure state; refund_id=%s",
                refund_id,
            )

        return {
            "status": Refund.Status.PROCESSING,
            "gateway_status": "manual_review_required",
            "detail": "Unexpected callback failure; manual reconciliation required.",
        }


@transaction.atomic
def approve_refund(*, refund_id, reviewer):
    _require_admin(reviewer)

    refund_ref = Refund.objects.filter(pk=refund_id).first()

    if refund_ref is None:
        raise ValidationError("Refund not found.")

    # Validate credentials before committing the refund to PROCESSING.
    # The callback also handles configuration changes after this check.
    _gateway_credentials()

    # Payment lock protects aggregate refundable balance.
    Payment.objects.select_for_update().get(
        pk=refund_ref.payment_id
    )

    refund = Refund.objects.select_for_update().get(pk=refund_id)

    if refund.status == Refund.Status.PROCESSING:
        raise ValidationError(
            "Refund is already processing. Use reconciliation."
        )

    if refund.status != Refund.Status.PENDING:
        raise ValidationError(
            "Only pending refunds can be approved."
        )

    refund.status = Refund.Status.APPROVED
    refund.reviewed_by = reviewer
    refund.reviewed_at = timezone.now()
    refund.save(
        update_fields=[
            "status",
            "reviewed_by",
            "reviewed_at",
            "updated_at",
        ]
    )

    # Persist PROCESSING before making the external request.
    refund.status = Refund.Status.PROCESSING
    refund.gateway_status = "initiating"
    refund.save(
        update_fields=[
            "status",
            "gateway_status",
            "updated_at",
        ]
    )

    refund_id = refund.pk

    # The outer transaction commits before the caller makes
    # the network request.
    transaction.on_commit(
        lambda: _run_refund_initiation_after_commit(refund_id)
    )

    return refund


@transaction.atomic
def reject_refund(*, refund_id, reviewer, reason=""):
    _require_admin(reviewer)

    refund_ref = Refund.objects.filter(pk=refund_id).first()

    if refund_ref is None:
        raise ValidationError("Refund not found.")

    Payment.objects.select_for_update().get(
        pk=refund_ref.payment_id
    )

    refund = Refund.objects.select_for_update().get(pk=refund_id)

    if refund.status != Refund.Status.PENDING:
        raise ValidationError(
            "Only pending refunds can be rejected."
        )

    refund.status = Refund.Status.REJECTED
    refund.reviewed_by = reviewer
    refund.reviewed_at = timezone.now()
    refund.failure_reason = (reason or "").strip()[:5000]
    refund.processed_at = timezone.now()

    refund.save(
        update_fields=[
            "status",
            "reviewed_by",
            "reviewed_at",
            "failure_reason",
            "processed_at",
            "updated_at",
        ]
    )

    return refund



def reconcile_refund(*, refund_id, actor):
    _require_admin(actor)

    # Read and lock the payment/refund in a consistent order.
    with transaction.atomic():
        initial = Refund.objects.filter(pk=refund_id).first()
        if initial is None:
            raise ValidationError("Refund not found.")

        Payment.objects.select_for_update().get(
            pk=initial.payment_id
        )
        refund = Refund.objects.select_for_update().get(pk=refund_id)

        if refund.status == Refund.Status.COMPLETED:
            return refund

        if refund.status != Refund.Status.PROCESSING:
            raise ValidationError(
                "Only processing refunds can be reconciled."
            )

        gateway_refund_id = refund.gateway_refund_id

        if not gateway_refund_id:
            # The initiation may have reached SSLCommerz even if its response
            # was lost. Never blindly submit another refund initiation.
            claim_is_fresh = (
                refund.gateway_status in {
                    "initiating",
                    "reconcile_initiating",
                }
                and refund.updated_at
                and (timezone.now() - refund.updated_at).total_seconds() < 120
            )

            if claim_is_fresh:
                return refund

            refund.gateway_status = "manual_review_required"
            refund.failure_reason = (
                "No gateway refund reference is available. Verify the refund "
                "directly with SSLCommerz before attempting another initiation."
            )
            refund.save(update_fields=[
                "gateway_status",
                "failure_reason",
                "updated_at",
            ])
            return refund

        payment_bank_id = refund.payment.gateway_transaction_id

    # Never hold database row locks while making an external HTTP request.

    store_id, password = _gateway_credentials()

    data = _gateway_get({
        "refund_ref_id": gateway_refund_id,
        "store_id": store_id,
        "store_passwd": password,
        "format": "json",
    })

    if data is None:
        return Refund.objects.get(pk=refund_id)

    returned_bank_id = data.get("bank_tran_id")
    returned_refund_id = data.get("refund_ref_id")
    returned_refund_trans_id = data.get("refund_trans_id")

    expected_refund_trans_id = (
        Refund.objects.only("refund_trans_id")
        .get(pk=refund_id)
        .refund_trans_id.hex[:30]
    )

    # A status response must identify both the original payment and
    # this exact gateway refund before it can mark the refund completed.
    reference_mismatch = (
        not returned_bank_id
        or str(returned_bank_id) != str(payment_bank_id)
        or not returned_refund_id
        or str(returned_refund_id) != str(gateway_refund_id)
        or (
            bool(returned_refund_trans_id)
            and str(returned_refund_trans_id) != expected_refund_trans_id
        )
    )

    # Apply the response only if the refund is still processing and
    # the gateway reference has not changed since the request began.
    with transaction.atomic():
        initial = Refund.objects.get(pk=refund_id)
        Payment.objects.select_for_update().get(pk=initial.payment_id)
        refund = Refund.objects.select_for_update().get(pk=refund_id)

        if (
            refund.status != Refund.Status.PROCESSING
            or refund.gateway_refund_id != gateway_refund_id
        ):
            return refund

        now = timezone.now()

        if reference_mismatch:
            refund.gateway_status = "invalid_response"
            refund.failure_reason = "Gateway refund reference mismatch."
            refund.save(update_fields=[
                "gateway_status",
                "failure_reason",
                "updated_at",
            ])
            return refund

        gateway_status = str(data.get("status", "")).lower()

        if gateway_status == "refunded":
            refund.status = Refund.Status.COMPLETED
            refund.gateway_status = "refunded"
            refund.failure_reason = ""
            refund.processed_at = now

        elif gateway_status in {"processing", "cancelled"}:
            # Cancelled is deliberately not treated as a completed refund.
            refund.gateway_status = gateway_status

        else:
            refund.gateway_status = gateway_status or "unknown"
            refund.failure_reason = str(
                data.get("errorReason") or ""
            )[:5000]

        refund.save(update_fields=[
            "status",
            "gateway_status",
            "failure_reason",
            "processed_at",
            "updated_at",
        ])

        return refund
