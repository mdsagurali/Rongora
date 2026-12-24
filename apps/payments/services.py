import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from apps.orders.models import Order, OrderItem

from django.db import transaction
from django.db.models import F
from django.utils import timezone
import requests

from django.conf import settings
from urllib.parse import urlparse

from rest_framework.exceptions import ValidationError
from apps.cart.models import Cart, CartItem, Coupon
from apps.catalog.models import Variant

import hashlib
import hmac
import re

from .models import (
    Payment,
    StockReservation,
    StockReservationItem,
)


RESERVATION_DURATION = timedelta(minutes=30)


@transaction.atomic
def reserve_stock(*, payment):
    """
    Reserve cart stock for a pending payment.

    Variant.stock is reduced immediately.
    """
    payment = (
        Payment.objects
        .select_for_update()
        .get(pk=payment.pk)
    )

    if payment.status != Payment.Status.PENDING:
        raise ValidationError("Only pending payments can reserve stock.")

    if hasattr(payment, "stock_reservation"):
        raise ValidationError("Stock reservation already exists.")

    try:
        cart = Cart.objects.get(user=payment.user)
    except Cart.DoesNotExist:
        raise ValidationError("Your cart is empty.")

    cart_items = list(
        CartItem.objects.filter(cart=cart).select_related(
            "product",
            "variant",
        )
    )

    if not cart_items:
        raise ValidationError("Your cart is empty.")

    variant_ids = sorted({
        item.variant_id for item in cart_items
    })

    locked_variants = {
        variant.pk: variant
        for variant in Variant.objects.select_for_update()
        .filter(pk__in=variant_ids)
        .order_by("pk")
    }

    for item in cart_items:
        variant = locked_variants.get(item.variant_id)

        if variant is None:
            raise ValidationError(
                "A selected product variant no longer exists."
            )

        if variant.product_id != item.product_id:
            raise ValidationError(
                "Invalid product variant in cart."
            )

        if not item.product.is_active:
            raise ValidationError(
                f"{item.product.name} is no longer available."
            )

        if variant.stock < item.quantity:
            raise ValidationError(
                f"Insufficient stock for {item.product.name}."
            )

    expires_at = timezone.now() + RESERVATION_DURATION

    reservation = StockReservation.objects.create(
        payment=payment,
        expires_at=expires_at,
    )

    for item in cart_items:
        updated = Variant.objects.filter(
            pk=item.variant_id,
            stock__gte=item.quantity,
        ).update(
            stock=F("stock") - item.quantity
        )

        if updated != 1:
            raise ValidationError(
                f"Insufficient stock for {item.product.name}."
            )

        StockReservationItem.objects.create(
            reservation=reservation,
            variant_id=item.variant_id,
            quantity=item.quantity,
        )

    payment.expires_at = expires_at
    payment.save(update_fields=["expires_at", "updated_at"])

    return reservation


@transaction.atomic
def release_stock_reservation(*, payment):
    """
    Release reserved stock and restore inventory.
    """
    reservation = (
        StockReservation.objects
        .select_for_update()
        .filter(payment=payment)
        .first()
    )

    if reservation is None:
        return False

    if reservation.status != StockReservation.Status.ACTIVE:
        return False

    items = list(
        reservation.items.select_for_update()
        .order_by("variant_id")
    )

    for item in items:
        Variant.objects.filter(
            pk=item.variant_id
        ).update(
            stock=F("stock") + item.quantity
        )

    reservation.status = StockReservation.Status.RELEASED
    reservation.save(update_fields=["status", "updated_at"])

    return True


@transaction.atomic
def consume_stock_reservation(*, payment):
    """
    Mark a reservation as consumed after successful payment.
    Stock is NOT deducted again.
    """
    reservation = (
        StockReservation.objects
        .select_for_update()
        .filter(payment=payment)
        .first()
    )

    if reservation is None:
        raise ValidationError("Stock reservation does not exist.")

    if reservation.status != StockReservation.Status.ACTIVE:
        raise ValidationError("Stock reservation is not active.")

    if reservation.expires_at <= timezone.now():
        raise ValidationError("Stock reservation has expired.")

    reservation.status = StockReservation.Status.CONSUMED
    reservation.save(update_fields=["status", "updated_at"])

    return reservation


@transaction.atomic
def release_expired_reservations(*, dry_run=False):
    """
    Release all active reservations that have expired.
    """
    now = timezone.now()

    expired_reservations = StockReservation.objects.filter(
        status=StockReservation.Status.ACTIVE,
        expires_at__lte=now,
    )

    if dry_run:
        return expired_reservations.count()

    expired_ids = list(
        expired_reservations.values_list("payment_id", flat=True)
    )

    released_count = 0

    for payment_id in expired_ids:
        payment = Payment.objects.get(pk=payment_id)

        if release_stock_reservation(payment=payment):
            released_count += 1

    return released_count




@transaction.atomic
def create_event_checkout_payment(
    *,
    user,
    invitation_token,
    variant_id,
    quantity,
    delivery_method,
    delivery_address="",
    tip_amount="0.00",
):
    """
    Create an event invitation payment without modifying the user's cart.
    Reserve the selected event product variant immediately.
    """
    from apps.events.models import Invitation

    if delivery_method not in Order.DeliveryMethod.values:
        raise ValidationError("Invalid delivery method.")

    if (
        delivery_method == Order.DeliveryMethod.DELIVERY
        and not delivery_address.strip()
    ):
        raise ValidationError("Delivery address is required.")

    try:
        tip_amount = Decimal(str(tip_amount))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Invalid tip amount.")

    if not tip_amount.is_finite() or tip_amount < 0:
        raise ValidationError("Invalid tip amount.")

    try:
        invitation = (
            Invitation.objects
            .select_for_update()
            .select_related("event", "event__selected_product")
            .get(token=invitation_token)
        )
    except Invitation.DoesNotExist:
        raise ValidationError("Invitation not found.")

    event = invitation.event
    now = timezone.now()

    if (
        invitation.email.lower() != user.email.strip().lower()
        or invitation.invited_user_id != user.pk
    ):
        raise ValidationError(
            "This invitation does not belong to your account."
        )

    if invitation.status != Invitation.Status.ACCEPTED:
        raise ValidationError("You must accept the invitation first.")

    if not event.is_active or event.order_deadline <= now:
        raise ValidationError("This event is no longer accepting orders.")

    if invitation.order_id:
        raise ValidationError("An order already exists for this invitation.")

    # Prevent another active checkout for this invitation.
    existing_payment = Payment.objects.filter(
        user=user,
        status=Payment.Status.PENDING,
        checkout_data__type="event",
        checkout_data__invitation_id=invitation.pk,
        expires_at__gt=now,
    ).first()

    if existing_payment:
        raise ValidationError(
            "A payment for this invitation is already pending."
        )

    try:
        variant = (
            Variant.objects
            .select_for_update()
            .select_related("product")
            .get(pk=variant_id)
        )
    except Variant.DoesNotExist:
        raise ValidationError("Selected variant does not exist.")

    product = variant.product

    if product.pk != event.selected_product_id:
        raise ValidationError(
            "Selected variant does not belong to the event product."
        )

    if not product.is_active:
        raise ValidationError("The event product is unavailable.")

    if quantity < 1 or quantity > 99:
        raise ValidationError("Invalid quantity.")

    if variant.stock < quantity:
        raise ValidationError("Insufficient stock.")

    unit_price = (
        product.price
        * (Decimal("100.00") - product.discount_percentage)
        / Decimal("100.00")
    ).quantize(Decimal("0.01"))

    subtotal = (unit_price * quantity).quantize(Decimal("0.01"))
    total_amount = (subtotal + tip_amount).quantize(Decimal("0.01"))

    if total_amount <= 0:
        raise ValidationError("Payment amount must be greater than zero.")

    checkout_data = {
        "type": "event",
        "event_id": event.pk,
        "invitation_id": invitation.pk,
        "delivery_method": delivery_method,
        "delivery_address": delivery_address,
        "coupon_code": "",
        "subtotal": str(subtotal),
        "discount_amount": "0.00",
        "delivery_fee": "0.00",
        "tip_amount": str(tip_amount),
        "total_amount": str(total_amount),
        "items": [{
            "product_id": product.pk,
            "variant_id": variant.pk,
            "product_name": product.name,
            "variant_size": variant.size,
            "quantity": quantity,
            "unit_price": str(unit_price),
            "discount_percentage": str(product.discount_percentage),
            "line_total": str(subtotal),
        }],
    }

    payment = Payment.objects.create(
        user=user,
        transaction_id=f"RONGORA-{uuid.uuid4().hex[:22].upper()}",
        amount=total_amount,
        currency="BDT",
        checkout_data=checkout_data,
    )

    expires_at = now + RESERVATION_DURATION

    reservation = StockReservation.objects.create(
        payment=payment,
        expires_at=expires_at,
    )

    updated = Variant.objects.filter(
        pk=variant.pk,
        stock__gte=quantity,
    ).update(stock=F("stock") - quantity)

    if updated != 1:
        raise ValidationError("Insufficient stock.")

    StockReservationItem.objects.create(
        reservation=reservation,
        variant=variant,
        quantity=quantity,
    )

    payment.expires_at = expires_at
    payment.save(update_fields=["expires_at", "updated_at"])

    return payment


def create_checkout_payment(
    *,
    user,
    delivery_method,
    delivery_address="",
    delivery_fee="0.00",
    tip_amount="0.00",
    coupon_code="",
):
    """
    Create a payment using a server-generated checkout snapshot.
    Reserve stock in the same database transaction.
    """

    # Validate delivery method.
    if delivery_method not in Order.DeliveryMethod.values:
        raise ValidationError("Invalid delivery method.")

    if (
        delivery_method == Order.DeliveryMethod.DELIVERY
        and not delivery_address.strip()
    ):
        raise ValidationError(
            "Delivery address is required for home delivery."
        )

    # Validate monetary inputs.
    try:
        delivery_fee = Decimal(str(delivery_fee))
        tip_amount = Decimal(str(tip_amount))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Invalid delivery fee or tip amount.")

    if (
        not delivery_fee.is_finite()
        or not tip_amount.is_finite()
        or delivery_fee < 0
        or tip_amount < 0
    ):
        raise ValidationError("Amounts cannot be negative or invalid.")

    # Lock the customer's cart.
    try:
        cart = Cart.objects.select_for_update().get(user=user)
    except Cart.DoesNotExist:
        raise ValidationError("Your cart is empty.")

    # Lock cart items.
    cart_items = list(
        CartItem.objects.select_for_update()
        .filter(cart=cart)
        .select_related("product", "variant")
        .order_by("variant_id")
    )

    if not cart_items:
        raise ValidationError("Your cart is empty.")

    subtotal = Decimal("0.00")
    items_snapshot = []

    # Generate immutable checkout item data.
    for cart_item in cart_items:
        product = cart_item.product
        variant = cart_item.variant

        if variant.product_id != product.pk:
            raise ValidationError("Invalid product variant in cart.")

        if not product.is_active:
            raise ValidationError(
                f"{product.name} is no longer available."
            )

        unit_price = (
            product.price
            * (Decimal("100.00") - product.discount_percentage)
            / Decimal("100.00")
        ).quantize(Decimal("0.01"))

        line_total = (
            unit_price * cart_item.quantity
        ).quantize(Decimal("0.01"))

        subtotal += line_total

        items_snapshot.append({
            "product_id": product.pk,
            "variant_id": variant.pk,
            "product_name": product.name,
            "variant_size": variant.size,
            "quantity": cart_item.quantity,
            "unit_price": str(unit_price),
            "discount_percentage": str(
                product.discount_percentage
            ),
            "line_total": str(line_total),
        })

    subtotal = subtotal.quantize(Decimal("0.01"))

    # Validate and calculate coupon discount.
    discount_amount = Decimal("0.00")

    if coupon_code:
        try:
            coupon = Coupon.objects.get(
                code__iexact=coupon_code,
                is_active=True,
            )
        except Coupon.DoesNotExist:
            raise ValidationError("Invalid coupon code.")

        now = timezone.now()

        if not coupon.valid_from <= now <= coupon.valid_until:
            raise ValidationError("Coupon has expired or is not active.")

        if subtotal < coupon.minimum_order_amount:
            raise ValidationError(
                "Minimum order amount not reached for this coupon."
            )

        discount_amount = (
            subtotal * coupon.discount_percentage
            / Decimal("100.00")
        ).quantize(Decimal("0.01"))

        discount_amount = min(discount_amount, subtotal)

    total_amount = (
        subtotal
        - discount_amount
        + delivery_fee
        + tip_amount
    ).quantize(Decimal("0.01"))

    if total_amount <= 0:
        raise ValidationError("Payment amount must be greater than zero.")

    # Create immutable checkout snapshot.
    checkout_data = {
        "delivery_method": delivery_method,
        "delivery_address": delivery_address,
        "coupon_code": coupon_code,
        "subtotal": str(subtotal),
        "discount_amount": str(discount_amount),
        "delivery_fee": str(delivery_fee),
        "tip_amount": str(tip_amount),
        "total_amount": str(total_amount),
        "items": items_snapshot,
    }

    payment = Payment.objects.create(
        user=user,
        transaction_id=f"RONGORA-{uuid.uuid4().hex[:22].upper()}",
        amount=total_amount,
        currency="BDT",
        checkout_data=checkout_data,
    )

    # Reserve stock before starting gateway checkout.
    reserve_stock(payment=payment)

    return payment





def validate_sslcommerz_payment(*, payment, val_id):
    """
    Validate a payment directly with SSLCommerz.

    Verifies:
        - Payment eligibility
        - Gateway response status
        - Transaction ID
        - Validation ID
        - Store ID (when returned)
        - Payment amount
        - Payment currency
        - Risk level

    This function does not mark payment as successful
    or create an order.
    """

    if (
        not isinstance(val_id, str)
        or not val_id.strip()
        or len(val_id) > 50
    ):
        raise ValidationError(
            "Invalid SSLCommerz validation ID."
        )

    if payment.status != Payment.Status.PENDING:
        raise ValidationError("Payment is not pending.")

    if payment.gateway != Payment.Gateway.SSLCOMMERZ:
        raise ValidationError("Unsupported payment gateway.")

    if settings.SSLCOMMERZ_IS_SANDBOX:
        validation_url = (
            "https://sandbox.sslcommerz.com/"
            "validator/api/validationserverAPI.php"
        )
    else:
        validation_url = (
            "https://securepay.sslcommerz.com/"
            "validator/api/validationserverAPI.php"
        )

    try:
        response = requests.get(
            validation_url,
            params={
                "val_id": val_id,
                "store_id": settings.SSLCOMMERZ_STORE_ID,
                "store_passwd": settings.SSLCOMMERZ_STORE_PASSWORD,
                "format": "json",
            },
            timeout=settings.SSLCOMMERZ_TIMEOUT,
        )

        response.raise_for_status()
        data = response.json()

    except (requests.RequestException, ValueError):
        raise ValidationError(
            "Could not validate payment with SSLCommerz."
        )

    if not isinstance(data, dict):
        raise ValidationError(
            "Invalid SSLCommerz response."
        )

    gateway_status = str(
        data.get("status", "")
    ).upper()

    if gateway_status not in {"VALID", "VALIDATED"}:
        raise ValidationError(
            "SSLCommerz payment is not valid."
        )

    if data.get("tran_id") != payment.transaction_id:
        raise ValidationError(
            "Transaction ID mismatch."
        )

    if data.get("val_id") != val_id:
        raise ValidationError(
            "Validation ID mismatch."
        )

    # Verify Store ID when the gateway returns it.
    gateway_store_id = data.get("store_id")

    if (
        gateway_store_id
        and str(gateway_store_id)
        != str(settings.SSLCOMMERZ_STORE_ID)
    ):
        raise ValidationError(
            "SSLCommerz store ID mismatch."
        )

    # Validate payment amount.
    try:
        gateway_amount = Decimal(
            str(data["amount"])
        ).quantize(Decimal("0.01"))

        expected_amount = Decimal(
            str(payment.amount)
        ).quantize(Decimal("0.01"))

    except (KeyError, InvalidOperation, TypeError, ValueError):
        raise ValidationError(
            "Invalid payment amount from gateway."
        )

    if (
        not gateway_amount.is_finite()
        or not expected_amount.is_finite()
        or gateway_amount != expected_amount
    ):
        raise ValidationError(
            "Payment amount mismatch."
        )

    # Validate currency.
    gateway_currency = str(
        data.get("currency", "")
    ).upper()

    if gateway_currency != payment.currency.upper():
        raise ValidationError(
            "Payment currency mismatch."
        )

    # Validate gateway risk level.
    risk_level = str(
        data.get("risk_level", "")
    ).strip()

    if risk_level not in {"0", "1"}:
        raise ValidationError(
            "Missing or invalid SSLCommerz risk level."
        )

    return data


def verify_sslcommerz_ipn_signature(payload):
    """
    Verify SSLCommerz IPN signature using verify_key and verify_sign.
    """
    verify_sign = payload.get("verify_sign")
    verify_key = payload.get("verify_key")

    if not isinstance(verify_sign, str) or not re.fullmatch(
        r"[a-fA-F0-9]{32}", verify_sign
    ):
        return False

    if not isinstance(verify_key, str) or not verify_key:
        return False

    keys = verify_key.split(",")
    required_keys = {
        "tran_id",
        "status",
        "val_id",
        "amount",
        "currency",
        "store_id",
    }

    if not required_keys.issubset(set(keys)):
        return False

    if (
        not keys
        or len(keys) != len(set(keys))
        or any(not re.fullmatch(r"[a-zA-Z0-9_]+", key) for key in keys)
        or "store_passwd" in keys
        or "verify_sign" in keys
        or "verify_key" in keys
    ):
        return False

    data = {}

    non_empty_keys = {
        "tran_id",
        "status",
        "amount",
        "currency",
        "store_id",
    }

    for key in keys:
        value = payload.get(key)

        if not isinstance(value, str):
            return False

        if key in non_empty_keys and not value.strip():
            return False

        data[key] = value

    if data.get("store_id") != str(settings.SSLCOMMERZ_STORE_ID):
        return False

    data["store_passwd"] = hashlib.md5(
        settings.SSLCOMMERZ_STORE_PASSWORD.encode("utf-8")
    ).hexdigest()

    hash_string = "&".join(
        f"{key}={data[key]}"
        for key in sorted(data)
    )

    expected_sign = hashlib.md5(
        hash_string.encode("utf-8")
    ).hexdigest()

    return hmac.compare_digest(
        expected_sign.lower(),
        verify_sign.lower(),
    )


def query_sslcommerz_transaction(*, payment):
    """
    Query SSLCommerz using the merchant transaction ID.
    Never trust callback status without this gateway response.
    """
    if payment.gateway != Payment.Gateway.SSLCOMMERZ:
        raise ValidationError("Unsupported payment gateway.")

    if settings.SSLCOMMERZ_IS_SANDBOX:
        query_url = (
            "https://sandbox.sslcommerz.com/"
            "validator/api/merchantTransIDvalidationAPI.php"
        )
    else:
        query_url = (
            "https://securepay.sslcommerz.com/"
            "validator/api/merchantTransIDvalidationAPI.php"
        )

    try:
        response = requests.get(
            query_url,
            params={
                "tran_id": payment.transaction_id,
                "store_id": settings.SSLCOMMERZ_STORE_ID,
                "store_passwd": settings.SSLCOMMERZ_STORE_PASSWORD,
                "format": "json",
                "v": 1,
            },
            timeout=settings.SSLCOMMERZ_TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()

    except (requests.RequestException, ValueError):
        raise ValidationError(
            "Could not query transaction with SSLCommerz."
        )

    if not isinstance(data, dict) or data.get("APIConnect") != "DONE":
        raise ValidationError("Invalid SSLCommerz transaction query.")

    elements = data.get("element")

    if not isinstance(elements, list):
        raise ValidationError(
            "Invalid transaction query response."
        )

    reported_count = data.get("no_of_trans_found")

    if reported_count is not None:
        try:
            reported_count = int(reported_count)
        except (TypeError, ValueError):
            raise ValidationError(
                "Invalid transaction count in gateway response."
            )

        if reported_count != len(elements):
            raise ValidationError(
                "Transaction count does not match gateway response."
            )

    matches = [
        item for item in elements
        if isinstance(item, dict)
        and item.get("tran_id") == payment.transaction_id
    ]

    if len(matches) != 1:
        raise ValidationError(
            "Transaction is missing or ambiguous at SSLCommerz."
        )

    result = matches[0]
    gateway_status = str(
        result.get("status", "")
    ).upper()

    if gateway_status not in {
        "VALID",
        "VALIDATED",
        "PENDING",
        "FAILED",
    }:
        raise ValidationError(
            "Unsupported transaction status from SSLCommerz."
        )

    currency = str(
        result.get("currency_type") or result.get("currency") or ""
    ).upper()

    amount_value = (
        result.get("currency_amount")
        if result.get("currency_type")
        else result.get("amount")
    )

    try:
        gateway_amount = Decimal(str(amount_value)).quantize(
            Decimal("0.01")
        )
        expected_amount = Decimal(str(payment.amount)).quantize(
            Decimal("0.01")
        )
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Invalid transaction amount.")

    if (
        not gateway_amount.is_finite()
        or gateway_amount != expected_amount
        or currency != payment.currency.upper()
    ):
        raise ValidationError(
            "Transaction amount or currency mismatch."
        )

    return result





def mark_payment_for_review(*, payment, gateway_data, val_id, reason):
    """
    Keep a gateway-confirmed payment for manual reconciliation.
    Never create an order or release stock automatically.
    """

    payment.status = Payment.Status.REVIEW_REQUIRED
    payment.review_reason = reason
    payment.risk_level = str(
        gateway_data.get("risk_level", "")
    ).strip()
    payment.gateway_validation_id = val_id
    payment.gateway_transaction_id = (
        gateway_data.get("bank_tran_id") or None
    )
    payment.validated_at = timezone.now()

    payment.save(
        update_fields=[
            "status",
            "review_reason",
            "risk_level",
            "gateway_validation_id",
            "gateway_transaction_id",
            "validated_at",
            "updated_at",
        ]
    )

    return None





@transaction.atomic
def create_custom_design_payment(*, custom_request_id, customer):
    """
    Create or reuse a pending payment for an accepted custom-design quote.
    Custom-design payments do not reserve product stock.
    """
    from apps.custom_design.models import CustomRequest

    custom_request = (
        CustomRequest.objects
        .select_for_update()
        .filter(pk=custom_request_id, customer=customer)
        .first()
    )

    if custom_request is None:
        raise ValidationError("Custom design request not found.")

    if custom_request.status == CustomRequest.Status.PAYMENT_PENDING:
        existing = (
            Payment.objects.filter(pk=custom_request.payment_id).first()
            if custom_request.payment_id
            else None
        )
        if (
            existing is not None
            and existing.status == Payment.Status.PENDING
            and existing.expires_at
            and existing.expires_at > timezone.now()
        ):
            return existing

        raise ValidationError(
            "An earlier payment attempt requires reconciliation."
        )

    if custom_request.status != CustomRequest.Status.QUOTE_ACCEPTED:
        raise ValidationError(
            "Accept the vendor quote before starting payment."
        )

    if custom_request.quote_amount is None:
        raise ValidationError("Vendor quote is missing.")

    amount = Decimal(str(custom_request.quote_amount)).quantize(
        Decimal("0.01")
    )

    if not amount.is_finite() or amount < Decimal("10.00"):
        raise ValidationError("Invalid custom-design quote amount.")

    if amount > Decimal("500000.00"):
        raise ValidationError("Payment amount exceeds the gateway limit.")

    if custom_request.delivery_method not in (
        CustomRequest.DeliveryMethod.DELIVERY,
        CustomRequest.DeliveryMethod.PICKUP,
    ):
        raise ValidationError("Invalid custom-design delivery method.")

    if (
        custom_request.delivery_method == CustomRequest.DeliveryMethod.DELIVERY
        and not custom_request.delivery_address.strip()
    ):
        raise ValidationError("Delivery address is missing.")

    now = timezone.now()

    checkout_data = {
        "type": "custom_design",
        "custom_request_id": custom_request.pk,
        "quote_amount": str(amount),
        "delivery_method": custom_request.delivery_method,
        "delivery_address": custom_request.delivery_address,
        "subtotal": str(amount),
        "discount_amount": "0.00",
        "delivery_fee": "0.00",
        "tip_amount": "0.00",
        "total_amount": str(amount),
    }

    payment = Payment.objects.create(
        user=customer,
        transaction_id=f"RONGORA-{uuid.uuid4().hex[:22].upper()}",
        amount=amount,
        currency="BDT",
        expires_at=now + RESERVATION_DURATION,
        checkout_data=checkout_data,
    )

    custom_request.payment = payment
    custom_request.status = CustomRequest.Status.PAYMENT_PENDING
    custom_request.save(
        update_fields=["payment", "status", "updated_at"]
    )

    return payment


def _is_custom_design_payment(payment):
    return (
        isinstance(payment.checkout_data, dict)
        and payment.checkout_data.get("type") == "custom_design"
    )


def process_successful_payment(*, payment_id, val_id):
    """
    Verify SSLCommerz payment and create an order exactly once.

    Gateway validation happens outside the database transaction.
    Payment, reservation and order processing happen atomically.
    """

    # Fetch payment before contacting the gateway.
    try:
        payment = Payment.objects.get(pk=payment_id)
    except Payment.DoesNotExist:
        raise ValidationError("Payment does not exist.")

    # Idempotency: return the existing order for repeated callbacks.
    if payment.status == Payment.Status.SUCCESS:
        if payment.order_id:
            return payment.order
        raise ValidationError(
            "Successful payment has no linked order. Manual reconciliation required."
        )
    if payment.status == Payment.Status.REVIEW_REQUIRED:
        return None

    # Verify directly with SSLCommerz outside the DB transaction.
    gateway_data = validate_sslcommerz_payment(
        payment=payment,
        val_id=val_id,
    )

    with transaction.atomic():
        # Lock payment to prevent concurrent order creation.
        payment = (
            Payment.objects
            .select_for_update()
            .get(pk=payment_id)
        )

        # Another callback may have changed the payment state.
        if payment.status == Payment.Status.REVIEW_REQUIRED:
            return None

        if payment.status == Payment.Status.SUCCESS:
            if payment.order_id:
                return payment.order

            raise ValidationError(
                "Successful payment has no linked order. Manual reconciliation required."
            )

        if payment.status != Payment.Status.PENDING:
            raise ValidationError("Payment is not pending.")

        risk_level = str(
            gateway_data.get("risk_level", "")
        ).strip()

        if risk_level == "1":
            return mark_payment_for_review(
                payment=payment,
                gateway_data=gateway_data,
                val_id=val_id,
                reason="gateway_risk_review",
            )

        payment.risk_level = risk_level

        # Recheck the verified gateway response against locked payment.
        if gateway_data.get("tran_id") != payment.transaction_id:
            raise ValidationError("Transaction ID mismatch.")

        if gateway_data.get("val_id") != val_id:
            raise ValidationError("Validation ID mismatch.")

        try:
            gateway_amount = Decimal(
                str(gateway_data["amount"])
            ).quantize(Decimal("0.01"))

            expected_amount = Decimal(
                str(payment.amount)
            ).quantize(Decimal("0.01"))
        except (KeyError, InvalidOperation, TypeError, ValueError):
            raise ValidationError("Invalid payment amount.")

        if (
            not gateway_amount.is_finite()
            or gateway_amount != expected_amount
            or str(gateway_data.get("currency", "")).upper()
            != str(payment.currency).upper()
        ):
            raise ValidationError("Payment details do not match.")

        # Custom-design payments do not use cart stock reservations.
        if _is_custom_design_payment(payment):
            from apps.custom_design.models import CustomRequest

            checkout_data = payment.checkout_data

            try:
                custom_request_id = int(checkout_data["custom_request_id"])
                quote_amount = Decimal(str(checkout_data["quote_amount"]))
                subtotal = Decimal(str(checkout_data["subtotal"]))
                discount = Decimal(str(checkout_data["discount_amount"]))
                delivery_fee = Decimal(str(checkout_data["delivery_fee"]))
                tip = Decimal(str(checkout_data["tip_amount"]))
                total = Decimal(str(checkout_data["total_amount"]))
                delivery_method = checkout_data["delivery_method"]
                delivery_address = checkout_data["delivery_address"]
            except (KeyError, TypeError, ValueError, InvalidOperation):
                return mark_payment_for_review(
                    payment=payment,
                    gateway_data=gateway_data,
                    val_id=val_id,
                    reason="custom_design_snapshot_invalid",
                )

            custom_request = (
                CustomRequest.objects
                .select_for_update()
                .filter(pk=custom_request_id)
                .first()
            )

            if (
                custom_request is None
                or custom_request.customer_id != payment.user_id
                or custom_request.payment_id != payment.pk
                or custom_request.status != CustomRequest.Status.PAYMENT_PENDING
                or custom_request.quote_amount is None
                or not all(value.is_finite() for value in (
                    quote_amount, subtotal, discount,
                    delivery_fee, tip, total,
                ))
                or quote_amount != expected_amount
                or quote_amount != custom_request.quote_amount
                or subtotal != quote_amount
                or discount != Decimal("0.00")
                or delivery_fee != Decimal("0.00")
                or tip != Decimal("0.00")
                or total != quote_amount
                or total != expected_amount
                or delivery_method != custom_request.delivery_method
                or delivery_address != custom_request.delivery_address
                or delivery_method not in Order.DeliveryMethod.values
                or (
                    delivery_method == Order.DeliveryMethod.DELIVERY
                    and not delivery_address.strip()
                )
            ):
                return mark_payment_for_review(
                    payment=payment,
                    gateway_data=gateway_data,
                    val_id=val_id,
                    reason="custom_design_request_mismatch",
                )

            if (
                payment.expires_at is None
                or payment.expires_at <= timezone.now()
            ):
                return mark_payment_for_review(
                    payment=payment,
                    gateway_data=gateway_data,
                    val_id=val_id,
                    reason="custom_design_payment_expired",
                )

            order = Order.objects.create(
                user=payment.user,
                delivery_method=delivery_method,
                delivery_address=delivery_address,
                coupon_code="",
                subtotal=quote_amount,
                discount_amount=Decimal("0.00"),
                delivery_fee=Decimal("0.00"),
                tip_amount=Decimal("0.00"),
                total_amount=quote_amount,
            )

            now = timezone.now()

            payment.status = Payment.Status.SUCCESS
            payment.order = order
            payment.gateway_validation_id = val_id
            payment.gateway_transaction_id = (
                gateway_data.get("bank_tran_id") or None
            )
            payment.risk_level = risk_level
            payment.review_reason = ""
            payment.validated_at = now
            payment.save(update_fields=[
                "status", "order", "gateway_validation_id",
                "gateway_transaction_id", "risk_level",
                "review_reason", "validated_at", "updated_at",
            ])

            custom_request.order = order
            custom_request.status = CustomRequest.Status.PAID
            custom_request.save(
                update_fields=["order", "status", "updated_at"]
            )

            return order

        # Event payments must belong to an accepted invitation.
        now = timezone.now()
        event_invitation = None
        checkout_snapshot = payment.checkout_data

        if (
            isinstance(checkout_snapshot, dict)
            and checkout_snapshot.get("type") == "event"
        ):
            from apps.events.models import Invitation

            try:
                invitation_id = int(checkout_snapshot["invitation_id"])
                event_id = int(checkout_snapshot["event_id"])
            except (KeyError, TypeError, ValueError):
                return mark_payment_for_review(
                    payment=payment,
                    gateway_data=gateway_data,
                    val_id=val_id,
                    reason="event_snapshot_invalid",
                )

            event_invitation = (
                Invitation.objects
                .select_for_update()
                .select_related("event")
                .filter(pk=invitation_id)
                .first()
            )

            if (
                event_invitation is None
                or event_invitation.event_id != event_id
                or event_invitation.invited_user_id != payment.user_id
                or event_invitation.email.lower()
                    != payment.user.email.strip().lower()
                or event_invitation.status != Invitation.Status.ACCEPTED
                or event_invitation.order_id is not None
                or not event_invitation.event.is_active
                or event_invitation.event.order_deadline <= now
            ):
                return mark_payment_for_review(
                    payment=payment,
                    gateway_data=gateway_data,
                    val_id=val_id,
                    reason="event_invitation_mismatch",
                )

        # Lock stock reservation.
        try:
            reservation = (
                StockReservation.objects
                .select_for_update()
                .get(payment=payment)
            )
        except StockReservation.DoesNotExist:
            return mark_payment_for_review(
                payment=payment,
                gateway_data=gateway_data,
                val_id=val_id,
                reason="reservation_missing",
            )

        if reservation.status != StockReservation.Status.ACTIVE:
            return mark_payment_for_review(
                payment=payment,
                gateway_data=gateway_data,
                val_id=val_id,
                reason="reservation_not_active",
            )

        now = timezone.now()

        if (
            reservation.expires_at is None
            or reservation.expires_at <= now
            or payment.expires_at is None
            or payment.expires_at <= now
        ):
            return mark_payment_for_review(
                payment=payment,
                gateway_data=gateway_data,
                val_id=val_id,
                reason="reservation_expired",
            )

        # Validate immutable checkout snapshot.
        checkout_data = payment.checkout_data

        try:
            items_snapshot = checkout_data["items"]

            subtotal = Decimal(str(checkout_data["subtotal"]))
            discount_amount = Decimal(
                str(checkout_data["discount_amount"])
            )
            delivery_fee = Decimal(str(checkout_data["delivery_fee"]))
            tip_amount = Decimal(str(checkout_data["tip_amount"]))
            total_amount = Decimal(str(checkout_data["total_amount"]))

            delivery_method = checkout_data["delivery_method"]
            delivery_address = checkout_data["delivery_address"]
            coupon_code = checkout_data.get("coupon_code", "")

        except (KeyError, InvalidOperation, TypeError, ValueError):
            raise ValidationError("Invalid checkout snapshot.")

        if (
            not isinstance(items_snapshot, list)
            or not items_snapshot
            or delivery_method not in Order.DeliveryMethod.values
        ):
            raise ValidationError("Invalid checkout snapshot.")

        if (
            not all(value.is_finite() for value in [
                subtotal,
                discount_amount,
                delivery_fee,
                tip_amount,
                total_amount,
            ])
            or subtotal < 0
            or discount_amount < 0
            or delivery_fee < 0
            or tip_amount < 0
            or total_amount <= 0
            or total_amount != expected_amount
        ):
            raise ValidationError("Invalid checkout amounts.")

        if (
            delivery_method == Order.DeliveryMethod.DELIVERY
            and not delivery_address.strip()
        ):
            raise ValidationError("Delivery address is missing.")

        # Validate snapshot items and compare them with reserved stock.
        snapshot_quantities = {}
        calculated_subtotal = Decimal("0.00")

        for item in items_snapshot:
            try:
                product_id = int(item["product_id"])
                variant_id = int(item["variant_id"])
                quantity = int(item["quantity"])

                unit_price = Decimal(str(item["unit_price"]))
                discount_percentage = Decimal(
                    str(item["discount_percentage"])
                )
                line_total = Decimal(str(item["line_total"]))

                product_name = item["product_name"]
                variant_size = item["variant_size"]

            except (KeyError, TypeError, ValueError, InvalidOperation):
                raise ValidationError("Invalid checkout item snapshot.")

            if (
                quantity <= 0
                or not all(value.is_finite() for value in [
                    unit_price,
                    discount_percentage,
                    line_total,
                ])
                or unit_price < 0
                or discount_percentage < 0
                or discount_percentage > 100
                or line_total != (
                    unit_price * quantity
                ).quantize(Decimal("0.01"))
            ):
                raise ValidationError("Invalid checkout item values.")

            if variant_id in snapshot_quantities:
                raise ValidationError("Duplicate variant in checkout snapshot.")

            calculated_subtotal += line_total

            snapshot_quantities[variant_id] = {
                "product_id": product_id,
                "quantity": quantity,
            }


        if event_invitation is not None:
            if (
                len(snapshot_quantities) != 1
                or next(iter(snapshot_quantities.values()))["product_id"]
                    != event_invitation.event.selected_product_id
            ):
                return mark_payment_for_review(
                    payment=payment,
                    gateway_data=gateway_data,
                    val_id=val_id,
                    reason="event_product_snapshot_mismatch",
                )

        calculated_subtotal = calculated_subtotal.quantize(
            Decimal("0.01")
        )

        if calculated_subtotal != subtotal:
            raise ValidationError(
                "Checkout subtotal does not match item totals."
            )

        expected_total = (
            subtotal - discount_amount + delivery_fee + tip_amount
        ).quantize(Decimal("0.01"))

        if expected_total != total_amount:
            raise ValidationError(
                "Checkout total does not match its components."
            )

        reservation_items = list(
            reservation.items.select_for_update()
            .order_by("variant_id")
        )

        reserved_quantities = {
            item.variant_id: item.quantity
            for item in reservation_items
        }

        if reserved_quantities != {
            variant_id: item["quantity"]
            for variant_id, item in snapshot_quantities.items()
        }:
            raise ValidationError(
                "Stock reservation does not match checkout snapshot."
            )

        # Lock variants and verify their product relationships.
        variant_ids = sorted(snapshot_quantities.keys())

        variants = {
            variant.pk: variant
            for variant in Variant.objects.select_for_update()
            .filter(pk__in=variant_ids)
            .order_by("pk")
        }

        if set(variants.keys()) != set(variant_ids):
            raise ValidationError("A reserved product variant no longer exists.")

        products = {}

        for variant_id, snapshot_item in snapshot_quantities.items():
            variant = variants[variant_id]

            if variant.product_id != snapshot_item["product_id"]:
                raise ValidationError("Product and variant do not match.")

            products[variant.product_id] = variant.product

        # Create order from the checkout snapshot, not current cart prices.
        order = Order.objects.create(
            user=payment.user,
            delivery_method=delivery_method,
            delivery_address=delivery_address,
            coupon_code=coupon_code,
            subtotal=subtotal,
            discount_amount=discount_amount,
            delivery_fee=delivery_fee,
            tip_amount=tip_amount,
            total_amount=total_amount,
        )

        for item in items_snapshot:
            product_id = int(item["product_id"])
            variant_id = int(item["variant_id"])

            OrderItem.objects.create(
                order=order,
                product=products[product_id],
                variant=variants[variant_id],
                product_name=item["product_name"],
                variant_size=item["variant_size"],
                quantity=int(item["quantity"]),
                unit_price=Decimal(str(item["unit_price"])),
                discount_percentage=Decimal(
                    str(item["discount_percentage"])
                ),
                line_total=Decimal(str(item["line_total"])),
            )

        # Consume reservation. Do not deduct stock again.
        reservation.status = StockReservation.Status.CONSUMED
        reservation.save(update_fields=["status", "updated_at"])

        # Event checkout must never modify the customer's cart.
        if event_invitation is None:
            # Remove only cart items unchanged since checkout.
            cart = (
                Cart.objects
                .select_for_update()
                .filter(user=payment.user)
                .first()
            )

            if cart:
                current_items = list(
                    CartItem.objects.select_for_update()
                    .filter(cart=cart)
                )

                for cart_item in current_items:
                    snapshot_item = snapshot_quantities.get(
                        cart_item.variant_id
                    )

                    if (
                        snapshot_item
                        and cart_item.product_id == snapshot_item["product_id"]
                        and cart_item.quantity == snapshot_item["quantity"]
                    ):
                        cart_item.delete()

        # Store successful payment and link the order.
        payment.status = Payment.Status.SUCCESS
        payment.order = order
        payment.gateway_validation_id = val_id
        payment.gateway_transaction_id = (
            gateway_data.get("bank_tran_id") or None
        )

        payment.risk_level = risk_level
        payment.review_reason = ""

        payment.validated_at = now

        payment.save(
            update_fields=[
                "status",
                "order",
                "gateway_validation_id",
                "gateway_transaction_id",
                "validated_at",
                "updated_at",
                "risk_level",
                "review_reason",
            ]
        )

        if event_invitation is not None:
            event_invitation.order = order
            event_invitation.save(
                update_fields=["order", "updated_at"]
            )

        return order




def finalize_gateway_failure(*, payment, gateway_data):
    """
    Finalize only a gateway-confirmed FAILED transaction.
    """
    gateway_status = str(
        gateway_data.get("status", "")
    ).upper()

    if gateway_status != "FAILED":
        raise ValidationError("Gateway has not confirmed a failure.")

    with transaction.atomic():
        locked_payment = (
            Payment.objects
            .select_for_update()
            .get(pk=payment.pk)
        )

        if locked_payment.status in {
            Payment.Status.SUCCESS,
            Payment.Status.REVIEW_REQUIRED,
        }:
            return locked_payment.status

        if locked_payment.status != Payment.Status.PENDING:
            return locked_payment.status

        if _is_custom_design_payment(locked_payment):
            from apps.custom_design.models import CustomRequest

            snapshot = locked_payment.checkout_data
            try:
                custom_request_id = int(snapshot["custom_request_id"])
            except (KeyError, TypeError, ValueError):
                locked_payment.status = Payment.Status.REVIEW_REQUIRED
                locked_payment.review_reason = "custom_design_snapshot_invalid"
                locked_payment.save(update_fields=[
                    "status", "review_reason", "updated_at",
                ])
                return locked_payment.status

            custom_request = (
                CustomRequest.objects
                .select_for_update()
                .filter(pk=custom_request_id)
                .first()
            )

            if (
                custom_request is None
                or custom_request.payment_id != locked_payment.pk
                or custom_request.customer_id != locked_payment.user_id
                or custom_request.status != CustomRequest.Status.PAYMENT_PENDING
            ):
                locked_payment.status = Payment.Status.REVIEW_REQUIRED
                locked_payment.review_reason = "custom_design_request_mismatch"
                locked_payment.save(update_fields=[
                    "status", "review_reason", "updated_at",
                ])
                return locked_payment.status

            locked_payment.status = Payment.Status.FAILED
            locked_payment.gateway_validation_id = (
                gateway_data.get("val_id") or None
            )
            locked_payment.gateway_transaction_id = (
                gateway_data.get("bank_tran_id") or None
            )
            locked_payment.save(update_fields=[
                "status", "gateway_validation_id",
                "gateway_transaction_id", "updated_at",
            ])

            custom_request.status = CustomRequest.Status.QUOTE_ACCEPTED
            custom_request.save(update_fields=["status", "updated_at"])

            return locked_payment.status

        reservation = (
            StockReservation.objects
            .select_for_update()
            .filter(payment=locked_payment)
            .first()
        )

        if (
            reservation is None
            or reservation.status != StockReservation.Status.ACTIVE
        ):
            locked_payment.status = Payment.Status.REVIEW_REQUIRED
            locked_payment.review_reason = "failure_reservation_mismatch"
            locked_payment.save(
                update_fields=[
                    "status",
                    "review_reason",
                    "updated_at",
                ]
            )
            return locked_payment.status

        release_stock_reservation(payment=locked_payment)

        locked_payment.status = Payment.Status.FAILED

        locked_payment.gateway_validation_id = (
            gateway_data.get("val_id") or None
        )
        locked_payment.gateway_transaction_id = (
            gateway_data.get("bank_tran_id") or None
        )

        locked_payment.save(
            update_fields=[
                "status",
                "gateway_validation_id",
                "gateway_transaction_id",
                "updated_at",
            ]
        )

        return locked_payment.status


def reconcile_sslcommerz_transaction(*, payment):
    """
    Query gateway and reconcile the local payment state.
    """
    if payment.status == Payment.Status.SUCCESS:
        return {
            "status": "SUCCESS",
            "order": payment.order,
        }

    if payment.status == Payment.Status.REVIEW_REQUIRED:
        return {"status": "REVIEW_REQUIRED"}

    if payment.status != Payment.Status.PENDING:
        return {"status": payment.status.upper()}

    gateway_data = query_sslcommerz_transaction(payment=payment)

    gateway_status = str(
        gateway_data.get("status", "")
    ).upper()

    if gateway_status in {"VALID", "VALIDATED"}:
        val_id = gateway_data.get("val_id")

        if not isinstance(val_id, str) or not val_id:
            raise ValidationError("Gateway validation ID is missing.")

        order = process_successful_payment(
            payment_id=payment.pk,
            val_id=val_id,
        )

        return {
            "status": (
                "SUCCESS" if order else "REVIEW_REQUIRED"
            ),
            "order": order,
        }

    if gateway_status == "FAILED":
        final_status = finalize_gateway_failure(
            payment=payment,
            gateway_data=gateway_data,
        )

        return {"status": final_status.upper()}

    return {"status": "PENDING"}






def create_sslcommerz_session(*, payment, payload):
    """
    Create at most one SSLCommerz session attempt per payment.

    The database lock is released before the network request.
    Ambiguous results retain the creation claim to prevent
    duplicate gateway sessions.
    """

    # Claim the session creation attempt in a short transaction.
    with transaction.atomic():
        locked_payment = (
            Payment.objects
            .select_for_update()
            .get(pk=payment.pk)
        )

        if locked_payment.status != Payment.Status.PENDING:
            raise ValidationError("Payment is not pending.")

        if locked_payment.gateway_page_url:
            return {
                "status": "SUCCESS",
                "GatewayPageURL": locked_payment.gateway_page_url,
                "sessionkey": locked_payment.gateway_session_key,
                "reused": True,
            }

        if (
            not locked_payment.expires_at
            or locked_payment.expires_at <= timezone.now()
        ):
            raise ValidationError("Payment reservation has expired.")

        if locked_payment.gateway != Payment.Gateway.SSLCOMMERZ:
            raise ValidationError("Unsupported payment gateway.")

        # An existing claim means a request was already attempted.
        if locked_payment.session_creation_started_at:
            return {
                "status": "UNKNOWN",
                "detail": (
                    "A gateway session creation attempt already exists. "
                    "Reconciliation is required before retrying."
                ),
            }

        locked_payment.session_creation_started_at = timezone.now()
        locked_payment.save(
            update_fields=[
                "session_creation_started_at",
                "updated_at",
            ]
        )

        payment_id = locked_payment.pk

    # No database transaction or row lock is held during this request.
    if settings.SSLCOMMERZ_IS_SANDBOX:
        gateway_url = (
            "https://sandbox.sslcommerz.com/gwprocess/v4/api.php"
        )
    else:
        gateway_url = (
            "https://securepay.sslcommerz.com/gwprocess/v4/api.php"
        )

    try:
        response = requests.post(
            gateway_url,
            data=payload,
            timeout=settings.SSLCOMMERZ_TIMEOUT,
        )
        response.raise_for_status()
        gateway_data = response.json()

    except (requests.RequestException, ValueError):
        return {
            "status": "UNKNOWN",
            "detail": (
                "Could not confirm gateway response. "
                "Payment reconciliation is required."
            ),
        }

    if not isinstance(gateway_data, dict):
        return {
            "status": "UNKNOWN",
            "detail": "Invalid gateway response. Reconciliation is required.",
        }

    gateway_status = str(
        gateway_data.get("status", "")
    ).upper()

    # A definite rejection can release the reservation.
    if gateway_status == "FAILED":
        with transaction.atomic():
            locked_payment = (
                Payment.objects
                .select_for_update()
                .get(pk=payment_id)
            )

            if locked_payment.status == Payment.Status.PENDING:
                if _is_custom_design_payment(locked_payment):
                    from apps.custom_design.models import CustomRequest

                    snapshot = locked_payment.checkout_data
                    try:
                        custom_request_id = int(
                            snapshot["custom_request_id"]
                        )
                    except (KeyError, TypeError, ValueError):
                        locked_payment.status = Payment.Status.REVIEW_REQUIRED
                        locked_payment.review_reason = (
                            "custom_design_snapshot_invalid"
                        )
                        locked_payment.save(update_fields=[
                            "status", "review_reason", "updated_at",
                        ])
                    else:
                        custom_request = (
                            CustomRequest.objects
                            .select_for_update()
                            .filter(pk=custom_request_id)
                            .first()
                        )

                        if (
                            custom_request is None
                            or custom_request.payment_id != locked_payment.pk
                            or custom_request.customer_id != locked_payment.user_id
                            or custom_request.status
                            != CustomRequest.Status.PAYMENT_PENDING
                        ):
                            locked_payment.status = Payment.Status.REVIEW_REQUIRED
                            locked_payment.review_reason = (
                                "custom_design_request_mismatch"
                            )
                            locked_payment.save(update_fields=[
                                "status", "review_reason", "updated_at",
                            ])
                        else:
                            locked_payment.status = Payment.Status.FAILED
                            locked_payment.save(update_fields=[
                                "status", "updated_at",
                            ])
                            custom_request.status = (
                                CustomRequest.Status.QUOTE_ACCEPTED
                            )
                            custom_request.save(update_fields=[
                                "status", "updated_at",
                            ])
                else:
                    locked_payment.status = Payment.Status.FAILED
                    locked_payment.save(
                        update_fields=["status", "updated_at"]
                    )
                    release_stock_reservation(payment=locked_payment)

        return {
            "status": "FAILED",
            "detail": "SSLCommerz rejected the payment session.",
        }

    if gateway_status != "SUCCESS":
        return {
            "status": "UNKNOWN",
            "detail": "Gateway session status is uncertain.",
        }

    gateway_page_url = gateway_data.get("GatewayPageURL")
    session_key = gateway_data.get("sessionkey", "")

    if not isinstance(gateway_page_url, str) or not gateway_page_url:
        return {
            "status": "UNKNOWN",
            "detail": "Gateway session URL is missing.",
        }

    if not isinstance(session_key, str):
        return {
            "status": "UNKNOWN",
            "detail": "Invalid gateway session key.",
        }

    try:
        parsed_url = urlparse(gateway_page_url)
        parsed_port = parsed_url.port
    except ValueError:
        return {
            "status": "UNKNOWN",
            "detail": (
                "Gateway returned a malformed session URL. "
                "Reconciliation is required."
            ),
        }

    allowed_host = (
        "sandbox.sslcommerz.com"
        if settings.SSLCOMMERZ_IS_SANDBOX
        else "securepay.sslcommerz.com"
    )

    if (
        parsed_url.scheme != "https"
        or parsed_url.hostname != allowed_host
        or parsed_url.username is not None
        or parsed_url.password is not None
        or parsed_port not in (None, 443)
        or len(gateway_page_url) > 500
        or len(session_key) > 100
    ):
        return {
            "status": "UNKNOWN",
            "detail": (
                "Gateway returned an invalid session response. "
                "Reconciliation is required."
            ),
        }

    # Persist the session without holding a lock during network I/O.
    with transaction.atomic():
        locked_payment = (
            Payment.objects
            .select_for_update()
            .get(pk=payment_id)
        )

        if locked_payment.status != Payment.Status.PENDING:
            return {
                "status": "UNKNOWN",
                "detail": (
                    "Payment status changed during session creation. "
                    "Manual reconciliation is required."
                ),
            }

        if locked_payment.gateway_page_url:
            return {
                "status": "SUCCESS",
                "GatewayPageURL": locked_payment.gateway_page_url,
                "sessionkey": locked_payment.gateway_session_key,
                "reused": True,
            }

        if _is_custom_design_payment(locked_payment):
            reservation_invalid = (
                locked_payment.expires_at is None
                or locked_payment.expires_at <= timezone.now()
            )
        else:
            reservation = (
                StockReservation.objects
                .select_for_update()
                .filter(payment=locked_payment)
                .first()
            )
            reservation_invalid = (
                reservation is None
                or reservation.status != StockReservation.Status.ACTIVE
                or reservation.expires_at is None
                or reservation.expires_at <= timezone.now()
                or locked_payment.expires_at is None
                or locked_payment.expires_at <= timezone.now()
            )

        if reservation_invalid:
            locked_payment.status = Payment.Status.REVIEW_REQUIRED
            locked_payment.review_reason = (
                "Gateway session was created, but the stock reservation "
                "is no longer active or has expired."
            )
            locked_payment.save(
                update_fields=[
                    "status",
                    "review_reason",
                    "updated_at",
                ]
            )

            return {
                "status": "UNKNOWN",
                "detail": (
                    "Reservation is no longer valid. "
                    "Manual reconciliation is required."
                ),
            }

        locked_payment.gateway_page_url = gateway_page_url
        locked_payment.gateway_session_key = session_key
        locked_payment.session_created_at = timezone.now()

        locked_payment.save(
            update_fields=[
                "gateway_page_url",
                "gateway_session_key",
                "session_created_at",
                "updated_at",
            ]
        )

    return {
        "status": "SUCCESS",
        "GatewayPageURL": gateway_page_url,
        "sessionkey": session_key,
        "reused": False,
    }