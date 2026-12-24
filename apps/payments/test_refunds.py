from apps.payments.refund_services import create_refund_request
from apps.core.models import SiteSetting
from apps.catalog.models import Category, Product, Variant
from apps.vendors.models import VendorProfile
from apps.orders.models import Order, OrderItem, ReturnRequest
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient
from decimal import Decimal
from datetime import timedelta

from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from requests.exceptions import Timeout
from rest_framework.exceptions import PermissionDenied

from apps.payments.models import Payment, Refund
from apps.payments.refund_services import (
    _gateway_refund_transaction_id,
    _initiate_gateway_refund,
    approve_refund,
    reconcile_refund,
    reject_refund,
)

User = get_user_model()


@override_settings(
    SSLCOMMERZ_STORE_ID="test-store",
    SSLCOMMERZ_STORE_PASSWORD="test-password",
    SSLCOMMERZ_IS_SANDBOX=True,
    SSLCOMMERZ_TIMEOUT=5,
)
class RefundGatewayWorkflowTests(TestCase):

    def setUp(self):
        self.customer = User.objects.create_user(
            email="refund-customer@example.com",
            password="TestPassword123!",
        )

        self.admin = User.objects.create_user(
            email="refund-admin@example.com",
            password="TestPassword123!",
        )
        self.admin.role = User.Role.ADMIN
        self.admin.is_staff = True
        self.admin.save(update_fields=["role", "is_staff"])

        self.payment = Payment.objects.create(
            user=self.customer,
            transaction_id="RONGORA-REFUND-001",
            gateway=Payment.Gateway.SSLCOMMERZ,
            gateway_transaction_id="BANK-TRANSACTION-001",
            amount="2000.00",
            status=Payment.Status.SUCCESS,
        )

        self.refund = Refund.objects.create(
            payment=self.payment,
            amount="500.00",
            reason="Completed product return",
            status=Refund.Status.PROCESSING,
        )

    @staticmethod
    def gateway_response(payload):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = payload
        return response

    def test_gateway_refund_transaction_id_is_30_chars(self):
        gateway_id = _gateway_refund_transaction_id(self.refund)

        self.assertEqual(len(gateway_id), 30)
        self.assertEqual(
            gateway_id,
            _gateway_refund_transaction_id(self.refund),
        )

    @patch("apps.payments.refund_services.requests.get")
    def test_gateway_initiation_success_keeps_processing(self, mock_get):
        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "success",
            "bank_tran_id": "BANK-TRANSACTION-001",
            "trans_id": "RONGORA-REFUND-001",
            "refund_ref_id": "GATEWAY-REFUND-001",
        })

        result = _initiate_gateway_refund(self.refund.pk)

        self.refund.refresh_from_db()

        self.assertEqual(result["status"], Refund.Status.PROCESSING)
        self.assertEqual(self.refund.status, Refund.Status.PROCESSING)
        self.assertEqual(
            self.refund.gateway_refund_id,
            "GATEWAY-REFUND-001",
        )
        self.assertEqual(self.refund.gateway_status, "success")

        params = mock_get.call_args.kwargs["params"]
        self.assertEqual(
            params["bank_tran_id"],
            "BANK-TRANSACTION-001",
        )
        self.assertEqual(
            len(params["refund_trans_id"]),
            30,
        )

    @patch("apps.payments.refund_services.requests.get")
    def test_gateway_processing_response_keeps_processing(self, mock_get):
        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "processing",
            "bank_tran_id": "BANK-TRANSACTION-001",
            "refund_ref_id": "GATEWAY-REFUND-002",
        })

        _initiate_gateway_refund(self.refund.pk)

        self.refund.refresh_from_db()

        self.assertEqual(self.refund.status, Refund.Status.PROCESSING)
        self.assertEqual(self.refund.gateway_status, "processing")

    @patch("apps.payments.refund_services.requests.get")
    def test_gateway_definite_failure_marks_failed(self, mock_get):
        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "failed",
            "errorReason": "Invalid bank transaction",
        })

        _initiate_gateway_refund(self.refund.pk)

        self.refund.refresh_from_db()

        self.assertEqual(self.refund.status, Refund.Status.FAILED)
        self.assertEqual(self.refund.gateway_status, "failed")
        self.assertIn("Invalid bank transaction", self.refund.failure_reason)

    @patch("apps.payments.refund_services.requests.get")
    def test_gateway_timeout_does_not_mark_failed(self, mock_get):
        mock_get.side_effect = Timeout("Gateway timed out")

        result = _initiate_gateway_refund(self.refund.pk)

        self.refund.refresh_from_db()

        self.assertEqual(result["status"], Refund.Status.PROCESSING)
        self.assertEqual(self.refund.status, Refund.Status.PROCESSING)
        self.assertEqual(self.refund.gateway_status, "unknown")

    @patch("apps.payments.refund_services.requests.get")
    def test_gateway_transaction_mismatch_is_not_accepted(self, mock_get):
        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "success",
            "bank_tran_id": "SOMEONE-ELSES-BANK-ID",
            "refund_ref_id": "WRONG-REFUND",
        })

        _initiate_gateway_refund(self.refund.pk)

        self.refund.refresh_from_db()

        self.assertEqual(self.refund.status, Refund.Status.PROCESSING)
        self.assertEqual(self.refund.gateway_status, "invalid_response")
        self.assertEqual(self.refund.gateway_refund_id, "")

    @patch("apps.payments.refund_services.requests.get")
    def test_reconcile_refunded_marks_completed(self, mock_get):
        self.refund.gateway_refund_id = "GATEWAY-REFUND-003"
        self.refund.save(update_fields=["gateway_refund_id"])

        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "refunded",
            "bank_tran_id": "BANK-TRANSACTION-001",
            "refund_ref_id": "GATEWAY-REFUND-003",
        })

        result = reconcile_refund(
            refund_id=self.refund.pk,
            actor=self.admin,
        )

        self.assertEqual(result.status, Refund.Status.COMPLETED)
        self.assertIsNotNone(result.processed_at)

    @patch("apps.payments.refund_services.requests.get")
    def test_reconcile_processing_keeps_processing(self, mock_get):
        self.refund.gateway_refund_id = "GATEWAY-REFUND-004"
        self.refund.save(update_fields=["gateway_refund_id"])

        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "processing",
            "bank_tran_id": "BANK-TRANSACTION-001",
            "refund_ref_id": "GATEWAY-REFUND-004",
        })

        result = reconcile_refund(
            refund_id=self.refund.pk,
            actor=self.admin,
        )

        self.assertEqual(result.status, Refund.Status.PROCESSING)

    @patch("apps.payments.refund_services.requests.get")
    def test_reconcile_cancelled_does_not_claim_completed(self, mock_get):
        self.refund.gateway_refund_id = "GATEWAY-REFUND-005"
        self.refund.save(update_fields=["gateway_refund_id"])

        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "cancelled",
            "bank_tran_id": "BANK-TRANSACTION-001",
            "refund_ref_id": "GATEWAY-REFUND-005",
        })

        result = reconcile_refund(
            refund_id=self.refund.pk,
            actor=self.admin,
        )

        self.assertEqual(result.status, Refund.Status.PROCESSING)
        self.assertEqual(result.gateway_status, "cancelled")

    @patch("apps.payments.refund_services.requests.get")
    def test_reconcile_reference_mismatch_stays_processing(self, mock_get):
        self.refund.gateway_refund_id = "GATEWAY-REFUND-006"
        self.refund.save(update_fields=["gateway_refund_id"])

        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "refunded",
            "bank_tran_id": "WRONG-BANK-ID",
            "refund_ref_id": "GATEWAY-REFUND-006",
        })

        result = reconcile_refund(
            refund_id=self.refund.pk,
            actor=self.admin,
        )

        self.assertEqual(result.status, Refund.Status.PROCESSING)
        self.assertEqual(result.gateway_status, "invalid_response")

    def test_customer_cannot_reconcile_gateway_refund(self):
        with self.assertRaises(PermissionDenied):
            reconcile_refund(
                refund_id=self.refund.pk,
                actor=self.customer,
            )

    def test_admin_can_reject_pending_refund(self):
        self.refund.status = Refund.Status.PENDING
        self.refund.save(update_fields=["status"])

        result = reject_refund(
            refund_id=self.refund.pk,
            reviewer=self.admin,
            reason="Manual review rejected",
        )

        self.assertEqual(result.status, Refund.Status.REJECTED)
        self.assertEqual(result.reviewed_by, self.admin)
        self.assertIsNotNone(result.reviewed_at)
        self.assertIn("Manual review rejected", result.failure_reason)

    def test_customer_cannot_reject_refund(self):
        self.refund.status = Refund.Status.PENDING
        self.refund.save(update_fields=["status"])

        with self.assertRaises(PermissionDenied):
            reject_refund(
                refund_id=self.refund.pk,
                reviewer=self.customer,
            )

    @patch("apps.payments.refund_services.requests.get")
    def test_admin_approval_initiates_gateway_after_commit(self, mock_get):
        self.refund.status = Refund.Status.PENDING
        self.refund.save(update_fields=["status"])

        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "success",
            "bank_tran_id": "BANK-TRANSACTION-001",
            "trans_id": "RONGORA-REFUND-001",
            "refund_ref_id": "GATEWAY-REFUND-007",
        })

        with self.captureOnCommitCallbacks(execute=True):
            approve_refund(
                refund_id=self.refund.pk,
                reviewer=self.admin,
            )

        self.refund.refresh_from_db()

        self.assertEqual(self.refund.status, Refund.Status.PROCESSING)
        self.assertEqual(
            self.refund.gateway_refund_id,
            "GATEWAY-REFUND-007",
        )
        self.assertEqual(self.refund.reviewed_by, self.admin)
        mock_get.assert_called_once()

    def test_customer_cannot_approve_refund(self):
        self.refund.status = Refund.Status.PENDING
        self.refund.save(update_fields=["status"])

        with self.assertRaises(PermissionDenied):
            approve_refund(
                refund_id=self.refund.pk,
                reviewer=self.customer,
            )


    @patch("apps.payments.refund_services.requests.get")
    def test_gateway_initiation_rejects_wrong_refund_transaction_id(self, mock_get):
        self.refund.status = Refund.Status.PROCESSING
        self.refund.save(update_fields=["status"])

        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "success",
            "bank_tran_id": "BANK-TRANSACTION-001",
            "trans_id": "RONGORA-REFUND-001",
            "refund_trans_id": "WRONG-REFUND-ID",
            "refund_ref_id": "GATEWAY-REFUND-WRONG",
        })

        from apps.payments.refund_services import _initiate_gateway_refund
        _initiate_gateway_refund(self.refund.pk)

        self.refund.refresh_from_db()
        self.assertEqual(self.refund.status, Refund.Status.PROCESSING)
        self.assertEqual(self.refund.gateway_status, "invalid_response")
        self.assertEqual(self.refund.gateway_refund_id, "")

    @patch("apps.payments.refund_services.requests.get")
    def test_reconcile_rejects_wrong_refund_transaction_id(self, mock_get):
        self.refund.gateway_refund_id = "GATEWAY-REFUND-008"
        self.refund.save(update_fields=["gateway_refund_id"])

        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "refunded",
            "bank_tran_id": "BANK-TRANSACTION-001",
            "refund_ref_id": "GATEWAY-REFUND-008",
            "refund_trans_id": "WRONG-REFUND-ID",
        })

        result = reconcile_refund(
            refund_id=self.refund.pk,
            actor=self.admin,
        )

        self.assertEqual(result.status, Refund.Status.PROCESSING)
        self.assertEqual(result.gateway_status, "invalid_response")


    @patch("apps.payments.refund_services.requests.get")
    def test_gateway_initiation_missing_refund_reference_stays_processing(self, mock_get):
        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "success",
            "bank_tran_id": "BANK-TRANSACTION-001",
        })

        result = _initiate_gateway_refund(self.refund.pk)
        self.refund.refresh_from_db()

        self.assertEqual(result["status"], Refund.Status.PROCESSING)
        self.assertEqual(self.refund.status, Refund.Status.PROCESSING)
        self.assertEqual(self.refund.gateway_status, "invalid_response")
        self.assertEqual(self.refund.gateway_refund_id, "")

    @patch("apps.payments.refund_services.requests.get")
    def test_reconcile_missing_bank_reference_never_completes(self, mock_get):
        self.refund.gateway_refund_id = "GATEWAY-REFUND-MISSING-BANK"
        self.refund.save(update_fields=["gateway_refund_id"])

        mock_get.return_value = self.gateway_response({
            "APIConnect": "DONE",
            "status": "refunded",
            "refund_ref_id": "GATEWAY-REFUND-MISSING-BANK",
        })

        result = reconcile_refund(
            refund_id=self.refund.pk,
            actor=self.admin,
        )

        self.assertEqual(result.status, Refund.Status.PROCESSING)
        self.assertEqual(result.gateway_status, "invalid_response")

    @patch("apps.payments.refund_services.requests.get")
    def test_stale_initiation_without_gateway_reference_requires_manual_review(self, mock_get):
        Refund.objects.filter(pk=self.refund.pk).update(
            gateway_status="unknown",
            updated_at=timezone.now() - timedelta(minutes=5),
        )

        result = reconcile_refund(
            refund_id=self.refund.pk,
            actor=self.admin,
        )

        self.assertEqual(result.status, Refund.Status.PROCESSING)
        self.assertEqual(result.gateway_status, "manual_review_required")
        self.assertIn("Verify the refund", result.failure_reason)
        mock_get.assert_not_called()

    @patch("apps.payments.refund_services.requests.get")
    def test_fresh_initiation_without_gateway_reference_does_not_retry(self, mock_get):
        Refund.objects.filter(pk=self.refund.pk).update(
            gateway_status="initiating",
            updated_at=timezone.now(),
        )

        result = reconcile_refund(
            refund_id=self.refund.pk,
            actor=self.admin,
        )

        self.assertEqual(result.status, Refund.Status.PROCESSING)
        self.assertEqual(result.gateway_status, "initiating")
        mock_get.assert_not_called()

    @patch(
        "apps.payments.refund_services._gateway_credentials",
        side_effect=ValidationError("SSLCommerz credentials are missing."),
    )
    def test_approval_with_missing_gateway_credentials_keeps_refund_pending(self, mock_credentials):
        self.refund.status = Refund.Status.PENDING
        self.refund.save(update_fields=["status"])

        with self.assertRaises(ValidationError):
            approve_refund(
                refund_id=self.refund.pk,
                reviewer=self.admin,
            )

        self.refund.refresh_from_db()
        self.assertEqual(self.refund.status, Refund.Status.PENDING)
        self.assertIsNone(self.refund.reviewed_at)
        mock_credentials.assert_called_once()


class RefundCreationIntegrationTests(TestCase):
    """
    Integration coverage for refund creation, amount allocation,
    reserved balance, and API access control.
    """

    def setUp(self):
        self.customer = User.objects.create_user(
            email="refund-integration-customer@example.com",
            password="TestPassword123!",
        )

        self.vendor_user = User.objects.create_user(
            email="refund-integration-vendor@example.com",
            password="TestPassword123!",
            role="vendor",
        )

        self.vendor = VendorProfile.objects.create(
            user=self.vendor_user,
            business_name="Refund Integration Vendor",
            application_status="approved",
        )

        self.category = Category.objects.create(
            name="Refund Integration Category",
            slug="refund-integration-category",
        )

        self.product = Product.objects.create(
            vendor=self.vendor,
            category=self.category,
            name="Refund Integration Product",
            slug="refund-integration-product",
            description="Product for refund integration tests",
            price=Decimal("100.00"),
            discount_percentage=Decimal("0.00"),
            is_active=True,
        )

        self.variant = Variant.objects.create(
            product=self.product,
            size="M",
            sku="REFUND-INTEGRATION-M",
            stock=20,
        )

        self.order = Order.objects.create(
            user=self.customer,
            delivery_method=Order.DeliveryMethod.DELIVERY,
            delivery_address="Dhaka, Bangladesh",
            subtotal=Decimal("200.00"),
            discount_amount=Decimal("10.00"),
            delivery_fee=Decimal("50.00"),
            tip_amount=Decimal("10.00"),
            total_amount=Decimal("250.00"),
        )

        now = timezone.now()

        self.item_one = OrderItem.objects.create(
            order=self.order,
            product=self.product,
            variant=self.variant,
            product_name=self.product.name,
            variant_size=self.variant.size,
            quantity=1,
            unit_price=Decimal("100.00"),
            discount_percentage=Decimal("0.00"),
            line_total=Decimal("100.00"),
            status=OrderItem.Status.DELIVERED,
            delivered_at=now,
        )

        self.item_two = OrderItem.objects.create(
            order=self.order,
            product=self.product,
            variant=self.variant,
            product_name=self.product.name,
            variant_size=self.variant.size,
            quantity=1,
            unit_price=Decimal("100.00"),
            discount_percentage=Decimal("0.00"),
            line_total=Decimal("100.00"),
            status=OrderItem.Status.DELIVERED,
            delivered_at=now,
        )

        self.return_one = ReturnRequest.objects.create(
            order_item=self.item_one,
            user=self.customer,
            reason="Product returned in original condition",
            status=ReturnRequest.Status.COMPLETED,
            completed_at=now,
        )

        self.return_two = ReturnRequest.objects.create(
            order_item=self.item_two,
            user=self.customer,
            reason="Second product returned",
            status=ReturnRequest.Status.COMPLETED,
            completed_at=now,
        )

        SiteSetting.objects.create(
            commission_percentage=Decimal("5.00"),
            payout_hold_hours=36,
            return_window_days=7,
        )

        self.payment = Payment.objects.create(
            user=self.customer,
            order=self.order,
            transaction_id="RONGORA-REFUND-INTEGRATION-001",
            gateway=Payment.Gateway.SSLCOMMERZ,
            gateway_transaction_id="BANK-REFUND-INTEGRATION-001",
            amount=Decimal("250.00"),
            status=Payment.Status.SUCCESS,
        )

        self.client = APIClient()

    def test_refund_amount_uses_allocated_coupon_discount(self):
        refund = create_refund_request(
            user=self.customer,
            return_request_id=self.return_one.pk,
        )

        # Coupon discount 10.00 is allocated equally:
        # each 100.00 item receives 5.00 discount.
        self.assertEqual(refund.amount, Decimal("95.00"))
        self.assertEqual(refund.payment_id, self.payment.pk)
        self.assertEqual(refund.return_request_id, self.return_one.pk)
        self.assertEqual(
            refund.reason,
            self.return_one.reason[:5000],
        )

    def test_duplicate_refund_for_same_return_is_rejected(self):
        create_refund_request(
            user=self.customer,
            return_request_id=self.return_one.pk,
        )

        with self.assertRaises(ValidationError):
            create_refund_request(
                user=self.customer,
                return_request_id=self.return_one.pk,
            )

        self.assertEqual(
            Refund.objects.filter(
                return_request=self.return_one
            ).count(),
            1,
        )

    def test_existing_reserved_refund_reduces_available_balance(self):
        # The existing refund has no return_request, representing
        # an older/legacy refund that still reserves payment balance.
        self.payment.amount = Decimal("150.00")
        self.payment.save(update_fields=["amount"])

        Refund.objects.create(
            payment=self.payment,
            amount=Decimal("60.00"),
            reason="Previously reserved refund",
            status=Refund.Status.PROCESSING,
        )

        # Eligible amount is 95.00, but only 90.00 remains.
        with self.assertRaises(ValidationError):
            create_refund_request(
                user=self.customer,
                return_request_id=self.return_one.pk,
            )

        self.assertEqual(
            Refund.objects.filter(payment=self.payment).count(),
            1,
        )

    def test_refund_cannot_be_created_before_return_completion(self):
        self.return_one.status = ReturnRequest.Status.RECEIVED
        self.return_one.save(update_fields=["status"])

        with self.assertRaises(ValidationError):
            create_refund_request(
                user=self.customer,
                return_request_id=self.return_one.pk,
            )

        self.assertFalse(
            Refund.objects.filter(
                return_request=self.return_one
            ).exists()
        )

    def test_vendor_cannot_list_or_view_customer_refunds(self):
        refund = Refund.objects.create(
            payment=self.payment,
            amount=Decimal("20.00"),
            reason="Private customer refund",
        )

        self.client.force_authenticate(user=self.vendor_user)

        list_response = self.client.get("/api/payments/refunds/")
        detail_response = self.client.get(
            f"/api/payments/refunds/{refund.pk}/"
        )

        self.assertEqual(list_response.status_code, 403)
        self.assertEqual(detail_response.status_code, 403)

    def test_inactive_admin_cannot_list_all_refunds(self):
        inactive_admin = User.objects.create_user(
            email="inactive-refund-admin@example.com",
            password="TestPassword123!",
            role=User.Role.ADMIN,
        )
        inactive_admin.is_staff = True
        inactive_admin.is_active = False
        inactive_admin.save(
            update_fields=["is_staff", "is_active"]
        )

        self.client.force_authenticate(user=inactive_admin)

        response = self.client.get("/api/payments/refunds/")

        self.assertEqual(response.status_code, 403)

    def test_active_admin_can_list_refunds(self):
        admin = User.objects.create_user(
            email="active-refund-admin@example.com",
            password="TestPassword123!",
            role=User.Role.ADMIN,
        )
        admin.is_staff = True
        admin.save(update_fields=["is_staff"])

        Refund.objects.create(
            payment=self.payment,
            amount=Decimal("20.00"),
            reason="Admin list test",
        )

        self.client.force_authenticate(user=admin)

        response = self.client.get("/api/payments/refunds/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
