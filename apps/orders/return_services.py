from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.models import User
from apps.core.models import SiteSetting
from apps.orders.models import Order, OrderItem, ReturnRequest
from apps.vendors.models import VendorProfile


ACTIVE_RETURN_STATUSES = (
    ReturnRequest.Status.PENDING,
    ReturnRequest.Status.APPROVED,
    ReturnRequest.Status.RECEIVED,
    ReturnRequest.Status.COMPLETED,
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
        raise PermissionDenied("Only active administrators can perform this action.")


def get_return_window_days():
    setting = SiteSetting.objects.order_by("-id").first()
    days = setting.return_window_days if setting else 7

    if isinstance(days, bool) or not isinstance(days, int) or days < 0:
        raise ValidationError("Return window configuration is invalid.")

    return days


def _validate_return_eligibility(*, order_item, user):
    if order_item.order.user_id != user.pk:
        raise ValidationError(
            "You can only request a return for your own order."
        )

    if order_item.status != OrderItem.Status.DELIVERED:
        raise ValidationError(
            "A return can only be requested for delivered items."
        )

    if not order_item.delivered_at:
        raise ValidationError(
            "Delivery timestamp is unavailable for this item."
        )

    deadline = order_item.delivered_at + timedelta(
        days=get_return_window_days()
    )

    if timezone.now() > deadline:
        raise ValidationError("The return window has expired.")

    if ReturnRequest.objects.filter(
        order_item=order_item,
        status__in=ACTIVE_RETURN_STATUSES,
    ).exists():
        raise ValidationError(
            "An active or completed return already exists for this item."
        )


@transaction.atomic
def create_return_request(*, user, order_item_id, reason):
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied("An active authenticated account is required.")

    if user.role != User.Role.CUSTOMER:
        raise PermissionDenied("Only customers can request returns.")

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A return reason is required."})

    if len(reason) > 5000:
        raise ValidationError({"reason": "Reason cannot exceed 5000 characters."})

    # Same parent-first locking convention as order item status updates.
    item_ref = OrderItem.objects.only("order_id").filter(
        pk=order_item_id
    ).first()

    if item_ref is None:
        raise ValidationError({"order_item": "Order item does not exist."})

    Order.objects.select_for_update().get(pk=item_ref.order_id)

    order_item = (
        OrderItem.objects.select_for_update()
        .select_related("order")
        .get(pk=order_item_id, order_id=item_ref.order_id)
    )

    _validate_return_eligibility(order_item=order_item, user=user)

    try:
        return ReturnRequest.objects.create(
            order_item=order_item,
            user=user,
            reason=reason,
        )
    except IntegrityError as exc:
        raise ValidationError(
            "An active return request already exists for this item."
        ) from exc


@transaction.atomic
def review_return_request(*, return_request_id, reviewer, decision):
    _require_admin(reviewer)

    if decision not in (
        ReturnRequest.Status.APPROVED,
        ReturnRequest.Status.REJECTED,
    ):
        raise ValidationError(
            {"decision": "Decision must be approved or rejected."}
        )

    return_ref = ReturnRequest.objects.only(
        "order_item_id"
    ).filter(pk=return_request_id).first()

    if return_ref is None:
        raise ValidationError("Return request does not exist.")

    item_ref = OrderItem.objects.only("order_id").get(
        pk=return_ref.order_item_id
    )
    Order.objects.select_for_update().get(pk=item_ref.order_id)
    OrderItem.objects.select_for_update().get(pk=return_ref.order_item_id)

    locked_return = ReturnRequest.objects.select_for_update().get(
        pk=return_request_id
    )

    if locked_return.status != ReturnRequest.Status.PENDING:
        raise ValidationError(
            "Only pending return requests can be reviewed."
        )

    locked_return.status = decision
    locked_return.reviewed_by = reviewer
    locked_return.reviewed_at = timezone.now()
    locked_return.save(
        update_fields=[
            "status",
            "reviewed_by",
            "reviewed_at",
            "updated_at",
        ]
    )

    return locked_return


@transaction.atomic
def receive_return_request(*, return_request_id, receiver):
    _require_admin(receiver)

    return_ref = ReturnRequest.objects.only(
        "order_item_id"
    ).filter(pk=return_request_id).first()

    if return_ref is None:
        raise ValidationError("Return request does not exist.")

    item_ref = OrderItem.objects.only("order_id").get(
        pk=return_ref.order_item_id
    )
    Order.objects.select_for_update().get(pk=item_ref.order_id)
    OrderItem.objects.select_for_update().get(pk=return_ref.order_item_id)

    locked_return = ReturnRequest.objects.select_for_update().get(
        pk=return_request_id
    )

    if locked_return.status != ReturnRequest.Status.APPROVED:
        raise ValidationError(
            "Only approved returns can be marked as received."
        )

    locked_return.status = ReturnRequest.Status.RECEIVED
    locked_return.received_by = receiver
    locked_return.received_at = timezone.now()
    locked_return.save(
        update_fields=[
            "status",
            "received_by",
            "received_at",
            "updated_at",
        ]
    )

    return locked_return


@transaction.atomic
def complete_return_request(*, return_request_id, reviewer):
    _require_admin(reviewer)

    return_ref = (
        ReturnRequest.objects.select_related(
            "order_item__product"
        )
        .filter(pk=return_request_id)
        .first()
    )

    if return_ref is None:
        raise ValidationError("Return request does not exist.")

    # Match create_vendor_earning() lock order:
    # VendorProfile -> Order -> OrderItem -> ReturnRequest.
    vendor_id = return_ref.order_item.product.vendor_id

    try:
        VendorProfile.objects.select_for_update().get(pk=vendor_id)
    except VendorProfile.DoesNotExist as exc:
        raise ValidationError(
            "The product vendor profile is unavailable; return cannot be completed."
        ) from exc

    order_id = return_ref.order_item.order_id
    Order.objects.select_for_update().get(pk=order_id)

    OrderItem.objects.select_for_update().get(
        pk=return_ref.order_item_id,
        order_id=order_id,
    )

    locked_return = ReturnRequest.objects.select_for_update().get(
        pk=return_request_id
    )

    if locked_return.status != ReturnRequest.Status.RECEIVED:
        raise ValidationError(
            "Only received returns can be completed."
        )

    locked_return.status = ReturnRequest.Status.COMPLETED
    locked_return.completed_by = reviewer
    locked_return.completed_at = timezone.now()
    locked_return.save(
        update_fields=[
            "status",
            "completed_by",
            "completed_at",
            "updated_at",
        ]
    )

    # Same transaction: if ledger reversal fails, completion rolls back too.
    from apps.wallet.services import reverse_vendor_earning

    reversal = reverse_vendor_earning(return_request=locked_return)

    return {
        "return_request": locked_return,
        "wallet_reversal": reversal,
    }
