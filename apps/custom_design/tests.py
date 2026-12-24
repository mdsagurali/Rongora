from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User
from apps.vendors.models import VendorProfile
from apps.payments.models import Payment, StockReservation
from apps.orders.models import Order, OrderItem

from .models import CustomRequest, Measurement
from apps.payments.services import (
    create_custom_design_payment,
    process_successful_payment,
    finalize_gateway_failure,
    create_sslcommerz_session,
)


class CustomDesignPaymentServiceTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            email="custom-customer@example.com",
            password="TestPass123!",
            role=User.Role.CUSTOMER,
            phone_number="+8801700000001",
            phone_verified=True,
        )

        self.vendor_user = User.objects.create_user(
            email="custom-vendor@example.com",
            password="TestPass123!",
            role=User.Role.VENDOR,
        )

        self.vendor = VendorProfile.objects.create(
            user=self.vendor_user,
            business_name="Custom Tailoring House",
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
        )

        self.measurement = Measurement.objects.create(
            user=self.customer,
            name="Default Measurement",
            unit=Measurement.Unit.CM,
            chest=Decimal("38.00"),
            waist=Decimal("32.00"),
            hip=Decimal("40.00"),
            shoulder=Decimal("17.00"),
        )

        self.custom_request = self.make_custom_request()

    def make_custom_request(self, **overrides):
        data = {
            "customer": self.customer,
            "vendor": self.vendor,
            "measurement": self.measurement,
            "reference_image": "custom-design/references/test.jpg",
            "description": "A custom formal shirt.",
            "status": CustomRequest.Status.QUOTE_ACCEPTED,
            "quote_amount": Decimal("2500.00"),
            "delivery_method": CustomRequest.DeliveryMethod.PICKUP,
            "delivery_address": "",
        }
        data.update(overrides)
        return CustomRequest.objects.create(**data)

    def create_payment(self, custom_request=None):
        custom_request = custom_request or self.custom_request
        return create_custom_design_payment(
            custom_request_id=custom_request.pk,
            customer=self.customer,
        )

    def test_creates_custom_payment_without_stock_reservation(self):
        payment = self.create_payment()

        self.custom_request.refresh_from_db()

        self.assertEqual(payment.user, self.customer)
        self.assertEqual(payment.amount, Decimal("2500.00"))
        self.assertEqual(payment.currency, "BDT")
        self.assertEqual(payment.status, Payment.Status.PENDING)
        self.assertEqual(
            payment.checkout_data["type"],
            "custom_design",
        )
        self.assertEqual(
            payment.checkout_data["custom_request_id"],
            self.custom_request.pk,
        )
        self.assertEqual(
            self.custom_request.status,
            CustomRequest.Status.PAYMENT_PENDING,
        )
        self.assertEqual(self.custom_request.payment_id, payment.pk)
        self.assertFalse(
            StockReservation.objects.filter(payment=payment).exists()
        )

    def test_reuses_existing_pending_payment(self):
        payment = self.create_payment()

        reused = self.create_payment()

        self.assertEqual(reused.pk, payment.pk)
        self.assertEqual(
            Payment.objects.filter(user=self.customer).count(),
            1,
        )

    def test_rejects_checkout_for_another_customer(self):
        other_customer = User.objects.create_user(
            email="other-customer@example.com",
            password="TestPass123!",
            role=User.Role.CUSTOMER,
        )

        with self.assertRaises(ValidationError):
            create_custom_design_payment(
                custom_request_id=self.custom_request.pk,
                customer=other_customer,
            )

    def test_rejects_checkout_before_quote_acceptance(self):
        self.custom_request.status = CustomRequest.Status.QUOTED
        self.custom_request.save(update_fields=["status"])

        with self.assertRaises(ValidationError):
            self.create_payment()

    def test_rejects_quote_below_gateway_minimum(self):
        self.custom_request.quote_amount = Decimal("5.00")
        self.custom_request.save(update_fields=["quote_amount"])

        with self.assertRaises(ValidationError):
            self.create_payment()

    def test_rejects_quote_above_gateway_maximum(self):
        self.custom_request.quote_amount = Decimal("500001.00")
        self.custom_request.save(update_fields=["quote_amount"])

        with self.assertRaises(ValidationError):
            self.create_payment()

    def test_pending_request_without_payment_fails_cleanly(self):
        self.custom_request.status = CustomRequest.Status.PAYMENT_PENDING
        self.custom_request.save(update_fields=["status"])

        with self.assertRaises(ValidationError):
            self.create_payment()

    def test_successful_payment_creates_order_without_order_items(self):
        payment = self.create_payment()

        gateway_data = {
            "status": "VALID",
            "tran_id": payment.transaction_id,
            "val_id": "CUSTOM-VAL-001",
            "amount": str(payment.amount),
            "currency": payment.currency,
            "risk_level": "0",
            "bank_tran_id": "CUSTOM-BANK-001",
        }

        with patch(
            "apps.payments.services.validate_sslcommerz_payment",
            return_value=gateway_data,
        ):
            order = process_successful_payment(
                payment_id=payment.pk,
                val_id="CUSTOM-VAL-001",
            )

        payment.refresh_from_db()
        self.custom_request.refresh_from_db()

        self.assertIsInstance(order, Order)
        self.assertEqual(order.user, self.customer)
        self.assertEqual(order.total_amount, Decimal("2500.00"))
        self.assertEqual(order.delivery_method, Order.DeliveryMethod.PICKUP)

        self.assertEqual(payment.status, Payment.Status.SUCCESS)
        self.assertEqual(payment.order_id, order.pk)

        self.assertEqual(
            self.custom_request.status,
            CustomRequest.Status.PAID,
        )
        self.assertEqual(self.custom_request.order_id, order.pk)

        self.assertEqual(OrderItem.objects.filter(order=order).count(), 0)
        self.assertFalse(
            StockReservation.objects.filter(payment=payment).exists()
        )

    def test_success_callback_is_idempotent(self):
        payment = self.create_payment()

        gateway_data = {
            "status": "VALID",
            "tran_id": payment.transaction_id,
            "val_id": "CUSTOM-VAL-002",
            "amount": str(payment.amount),
            "currency": payment.currency,
            "risk_level": "0",
            "bank_tran_id": "CUSTOM-BANK-002",
        }

        with patch(
            "apps.payments.services.validate_sslcommerz_payment",
            return_value=gateway_data,
        ) as gateway_validation:
            first_order = process_successful_payment(
                payment_id=payment.pk,
                val_id="CUSTOM-VAL-002",
            )
            second_order = process_successful_payment(
                payment_id=payment.pk,
                val_id="CUSTOM-VAL-002",
            )

        self.assertEqual(first_order.pk, second_order.pk)
        self.assertEqual(Order.objects.filter(user=self.customer).count(), 1)
        gateway_validation.assert_called_once()

    def test_expired_custom_payment_is_not_completed(self):
        payment = self.create_payment()
        payment.expires_at = timezone.now() - timedelta(minutes=1)
        payment.save(update_fields=["expires_at"])

        gateway_data = {
            "status": "VALID",
            "tran_id": payment.transaction_id,
            "val_id": "CUSTOM-VAL-003",
            "amount": str(payment.amount),
            "currency": payment.currency,
            "risk_level": "0",
            "bank_tran_id": "CUSTOM-BANK-003",
        }

        with patch(
            "apps.payments.services.validate_sslcommerz_payment",
            return_value=gateway_data,
        ):
            result = process_successful_payment(
                payment_id=payment.pk,
                val_id="CUSTOM-VAL-003",
            )

        payment.refresh_from_db()
        self.custom_request.refresh_from_db()

        self.assertIsNone(result)
        self.assertEqual(payment.status, Payment.Status.REVIEW_REQUIRED)
        self.assertEqual(
            self.custom_request.status,
            CustomRequest.Status.PAYMENT_PENDING,
        )
        self.assertFalse(Order.objects.filter(user=self.customer).exists())

    def test_gateway_confirmed_failure_restores_quote_accepted(self):
        payment = self.create_payment()

        result = finalize_gateway_failure(
            payment=payment,
            gateway_data={
                "status": "FAILED",
                "val_id": "CUSTOM-FAIL-001",
                "bank_tran_id": "CUSTOM-BANK-FAIL-001",
            },
        )

        payment.refresh_from_db()
        self.custom_request.refresh_from_db()

        self.assertEqual(result, Payment.Status.FAILED)
        self.assertEqual(payment.status, Payment.Status.FAILED)
        self.assertEqual(
            self.custom_request.status,
            CustomRequest.Status.QUOTE_ACCEPTED,
        )

        self.assertFalse(
            StockReservation.objects.filter(payment=payment).exists()
        )

    def test_non_failed_gateway_response_cannot_finalize_failure(self):
        payment = self.create_payment()

        with self.assertRaises(ValidationError):
            finalize_gateway_failure(
                payment=payment,
                gateway_data={"status": "VALID"},
            )

        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PENDING)

    @override_settings(
        SSLCOMMERZ_IS_SANDBOX=True,
        SSLCOMMERZ_TIMEOUT=10,
    )
    @patch("apps.payments.services.requests.post")
    def test_successful_gateway_session_does_not_require_stock_reservation(
        self,
        mock_post,
    ):
        payment = self.create_payment()

        mock_response = SimpleNamespace(
            json=lambda: {
                "status": "SUCCESS",
                "GatewayPageURL": (
                    "https://sandbox.sslcommerz.com/gwprocess/v4/"
                    "example-session"
                ),
                "sessionkey": "CUSTOM-SESSION-001",
            },
            raise_for_status=lambda: None,
        )
        mock_post.return_value = mock_response

        result = create_sslcommerz_session(
            payment=payment,
            payload={"tran_id": payment.transaction_id},
        )

        payment.refresh_from_db()

        self.assertEqual(result["status"], "SUCCESS")
        self.assertFalse(result["reused"])
        self.assertEqual(
            payment.gateway_session_key,
            "CUSTOM-SESSION-001",
        )
        self.assertTrue(payment.gateway_page_url)
        self.assertFalse(
            StockReservation.objects.filter(payment=payment).exists()
        )

    @override_settings(
        SSLCOMMERZ_IS_SANDBOX=True,
        SSLCOMMERZ_TIMEOUT=10,
    )
    @patch("apps.payments.services.requests.post")
    def test_gateway_session_rejection_restores_quote(self, mock_post):
        payment = self.create_payment()

        mock_response = SimpleNamespace(
            json=lambda: {"status": "FAILED"},
            raise_for_status=lambda: None,
        )
        mock_post.return_value = mock_response

        result = create_sslcommerz_session(
            payment=payment,
            payload={"tran_id": payment.transaction_id},
        )

        payment.refresh_from_db()
        self.custom_request.refresh_from_db()

        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(payment.status, Payment.Status.FAILED)
        self.assertEqual(
            self.custom_request.status,
            CustomRequest.Status.QUOTE_ACCEPTED,
        )
        self.assertFalse(
            StockReservation.objects.filter(payment=payment).exists()
        )



    def test_vendor_can_submit_quote_for_submitted_request(self):
        from apps.custom_design.services import submit_quote

        self.custom_request.status = CustomRequest.Status.SUBMITTED
        self.custom_request.quote_amount = None
        self.custom_request.save(
            update_fields=["status", "quote_amount"]
        )

        result = submit_quote(
            request_id=self.custom_request.pk,
            vendor_user=self.vendor_user,
            quote_amount=Decimal("3200.00"),
            estimated_completion_days=7,
            vendor_note="Premium fabric included.",
        )

        self.assertEqual(result.status, CustomRequest.Status.QUOTED)
        self.assertEqual(result.quote_amount, Decimal("3200.00"))
        self.assertEqual(result.estimated_completion_days, 7)
        self.assertEqual(result.vendor_note, "Premium fabric included.")

    def test_vendor_can_reject_submitted_request(self):
        from apps.custom_design.services import reject_custom_request

        self.custom_request.status = CustomRequest.Status.SUBMITTED
        self.custom_request.save(update_fields=["status"])

        result = reject_custom_request(
            request_id=self.custom_request.pk,
            vendor_user=self.vendor_user,
            rejection_reason="Requested design cannot be produced.",
        )

        self.assertEqual(result.status, CustomRequest.Status.REJECTED)
        self.assertEqual(
            result.rejection_reason,
            "Requested design cannot be produced.",
        )

    def test_vendor_cannot_reject_already_quoted_request(self):
        from apps.custom_design.services import reject_custom_request

        self.custom_request.status = CustomRequest.Status.QUOTED
        self.custom_request.save(update_fields=["status"])

        with self.assertRaises(ValidationError):
            reject_custom_request(
                request_id=self.custom_request.pk,
                vendor_user=self.vendor_user,
                rejection_reason="Cannot proceed.",
            )

    def test_customer_can_accept_quote_for_pickup(self):
        from apps.custom_design.services import accept_custom_quote

        self.custom_request.status = CustomRequest.Status.QUOTED
        self.custom_request.save(update_fields=["status"])

        result = accept_custom_quote(
            request_id=self.custom_request.pk,
            customer=self.customer,
            delivery_method=CustomRequest.DeliveryMethod.PICKUP,
        )

        self.assertEqual(
            result.status,
            CustomRequest.Status.QUOTE_ACCEPTED,
        )
        self.assertEqual(
            result.delivery_method,
            CustomRequest.DeliveryMethod.PICKUP,
        )
        self.assertEqual(result.delivery_address, "")

    def test_quote_acceptance_rejects_invalid_delivery_method(self):
        from apps.custom_design.services import accept_custom_quote

        self.custom_request.status = CustomRequest.Status.QUOTED
        self.custom_request.save(update_fields=["status"])

        with self.assertRaises(ValidationError):
            accept_custom_quote(
                request_id=self.custom_request.pk,
                customer=self.customer,
                delivery_method="invalid",
            )

    def test_quote_acceptance_requires_address_for_delivery(self):
        from apps.custom_design.services import accept_custom_quote

        self.custom_request.status = CustomRequest.Status.QUOTED
        self.custom_request.save(update_fields=["status"])

        with self.assertRaises(ValidationError):
            accept_custom_quote(
                request_id=self.custom_request.pk,
                customer=self.customer,
                delivery_method=CustomRequest.DeliveryMethod.DELIVERY,
            )

    def test_quote_acceptance_rejects_address_for_pickup(self):
        from apps.custom_design.services import accept_custom_quote

        self.custom_request.status = CustomRequest.Status.QUOTED
        self.custom_request.save(update_fields=["status"])

        # A non-null object is enough to verify that pickup rejects
        # an address before trying to read its fields.
        with self.assertRaises(ValidationError):
            accept_custom_quote(
                request_id=self.custom_request.pk,
                customer=self.customer,
                delivery_method=CustomRequest.DeliveryMethod.PICKUP,
                address=object(),
            )


class CustomDesignDeliveryIntegrationTests(TestCase):
    def setUp(self):
        from apps.orders.models import Order

        self.customer = User.objects.create_user(
            email="custom-delivery-customer@example.com",
            password="TestPass123!",
            role=User.Role.CUSTOMER,
        )

        self.vendor_user = User.objects.create_user(
            email="custom-delivery-vendor@example.com",
            password="TestPass123!",
            role=User.Role.VENDOR,
        )

        self.vendor = VendorProfile.objects.create(
            user=self.vendor_user,
            business_name="Custom Delivery Vendor",
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
        )

        self.measurement = Measurement.objects.create(
            user=self.customer,
            name="Delivery Measurement",
            unit=Measurement.Unit.CM,
            chest=Decimal("38.00"),
            waist=Decimal("32.00"),
            hip=Decimal("40.00"),
            shoulder=Decimal("17.00"),
        )

        self.order = Order.objects.create(
            user=self.customer,
            delivery_method=Order.DeliveryMethod.DELIVERY,
            delivery_address="Dhaka, Bangladesh",
            subtotal=Decimal("2500.00"),
            discount_amount=Decimal("0.00"),
            delivery_fee=Decimal("0.00"),
            tip_amount=Decimal("0.00"),
            total_amount=Decimal("2500.00"),
        )

        self.custom_request = CustomRequest.objects.create(
            customer=self.customer,
            vendor=self.vendor,
            measurement=self.measurement,
            reference_image="custom-design/references/delivery-test.jpg",
            description="Custom delivery integration test.",
            status=CustomRequest.Status.IN_PROGRESS,
            quote_amount=Decimal("2500.00"),
            delivery_method=CustomRequest.DeliveryMethod.DELIVERY,
            delivery_address="Dhaka, Bangladesh",
            order=self.order,
        )

    def create_online_driver(self):
        from apps.delivery.models import DriverProfile

        user = User.objects.create_user(
            email="custom-delivery-driver@example.com",
            password="TestPass123!",
            role=User.Role.DRIVER,
        )

        return DriverProfile.objects.create(
            user=user,
            profile_photo="",
            nid_front="",
            nid_back="",
            driving_license="",
            vehicle_document="",
            vehicle_type="Motorcycle",
            vehicle_registration_number="CUSTOM-DELIVERY-REG-001",
            application_status=DriverProfile.ApplicationStatus.APPROVED,
            kyc_status=DriverProfile.KYCStatus.VERIFIED,
            is_online=True,
        )

    def test_ready_for_delivery_creates_assignment_and_offer(self):
        from apps.delivery.models import DeliveryAssignment, DriverOffer
        from apps.custom_design.services import update_production_status

        driver = self.create_online_driver()

        update_production_status(
            request_id=self.custom_request.pk,
            vendor_user=self.vendor_user,
            new_status=CustomRequest.Status.READY_FOR_DELIVERY,
        )

        assignment = DeliveryAssignment.objects.get(order=self.order)
        offer = DriverOffer.objects.get(assignment=assignment)

        self.assertEqual(offer.driver, driver)
        self.assertEqual(offer.status, DriverOffer.Status.PENDING)
        self.assertEqual(assignment.status, DeliveryAssignment.Status.PENDING)

    def test_correct_otp_completes_custom_request_and_order(self):
        from apps.delivery.models import DeliveryAssignment, DriverOffer
        from apps.delivery.services import (
            respond_to_driver_offer,
            update_driver_assignment_status,
            generate_customer_delivery_otp,
            verify_delivery_otp,
        )
        from apps.custom_design.services import update_production_status
        from apps.orders.models import Order

        driver_profile = self.create_online_driver()

        update_production_status(
            request_id=self.custom_request.pk,
            vendor_user=self.vendor_user,
            new_status=CustomRequest.Status.READY_FOR_DELIVERY,
        )

        assignment = DeliveryAssignment.objects.get(order=self.order)
        offer = DriverOffer.objects.get(assignment=assignment)

        respond_to_driver_offer(
            offer=offer,
            driver=driver_profile.user,
            accept=True,
        )

        update_driver_assignment_status(
            assignment=assignment,
            driver=driver_profile.user,
            new_status=DeliveryAssignment.Status.PICKED_UP,
        )

        update_driver_assignment_status(
            assignment=assignment,
            driver=driver_profile.user,
            new_status=DeliveryAssignment.Status.ON_THE_WAY,
        )

        otp = generate_customer_delivery_otp(
            assignment=assignment,
            customer=self.customer,
        )

        completed_assignment = verify_delivery_otp(
            assignment=assignment,
            driver=driver_profile.user,
            otp=otp,
        )

        self.custom_request.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(
            completed_assignment.status,
            DeliveryAssignment.Status.DELIVERED,
        )
        self.assertEqual(
            self.custom_request.status,
            CustomRequest.Status.COMPLETED,
        )
        self.assertEqual(self.order.status, Order.Status.DELIVERED)
        self.assertEqual(self.order.items.count(), 0)

    def test_pickup_custom_request_never_creates_assignment(self):
        from apps.delivery.models import DeliveryAssignment
        from apps.orders.models import Order
        from apps.custom_design.services import update_production_status

        self.order.delivery_method = Order.DeliveryMethod.PICKUP
        self.order.save(update_fields=["delivery_method"])

        self.custom_request.delivery_method = (
            CustomRequest.DeliveryMethod.PICKUP
        )
        self.custom_request.save(update_fields=["delivery_method"])

        result = update_production_status(
            request_id=self.custom_request.pk,
            vendor_user=self.vendor_user,
            new_status=CustomRequest.Status.READY_FOR_PICKUP,
        )

        self.assertEqual(
            result.status,
            CustomRequest.Status.READY_FOR_PICKUP,
        )
        self.assertFalse(
            DeliveryAssignment.objects.filter(order=self.order).exists()
        )


    def test_complete_pickup_marks_request_and_order_delivered(self):
        from apps.orders.models import Order
        from apps.custom_design.services import (
            complete_custom_pickup,
            update_production_status,
        )

        self.order.delivery_method = Order.DeliveryMethod.PICKUP
        self.order.save(update_fields=["delivery_method"])

        self.custom_request.delivery_method = CustomRequest.DeliveryMethod.PICKUP
        self.custom_request.save(update_fields=["delivery_method"])

        update_production_status(
            request_id=self.custom_request.pk,
            vendor_user=self.vendor_user,
            new_status=CustomRequest.Status.READY_FOR_PICKUP,
        )

        result = complete_custom_pickup(
            request_id=self.custom_request.pk,
            vendor_user=self.vendor_user,
        )

        self.custom_request.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(result.status, CustomRequest.Status.COMPLETED)
        self.assertEqual(
            self.custom_request.status,
            CustomRequest.Status.COMPLETED,
        )
        self.assertEqual(self.order.status, Order.Status.DELIVERED)

    def test_pickup_completion_rejects_duplicate_confirmation(self):
        from rest_framework.exceptions import ValidationError
        from apps.orders.models import Order
        from apps.custom_design.services import (
            complete_custom_pickup,
            update_production_status,
        )

        self.order.delivery_method = Order.DeliveryMethod.PICKUP
        self.order.save(update_fields=["delivery_method"])

        self.custom_request.delivery_method = CustomRequest.DeliveryMethod.PICKUP
        self.custom_request.save(update_fields=["delivery_method"])

        update_production_status(
            request_id=self.custom_request.pk,
            vendor_user=self.vendor_user,
            new_status=CustomRequest.Status.READY_FOR_PICKUP,
        )

        complete_custom_pickup(
            request_id=self.custom_request.pk,
            vendor_user=self.vendor_user,
        )

        with self.assertRaises(ValidationError):
            complete_custom_pickup(
                request_id=self.custom_request.pk,
                vendor_user=self.vendor_user,
            )

    def test_pickup_completion_rejects_another_vendor(self):
        from rest_framework.exceptions import ValidationError
        from apps.custom_design.services import complete_custom_pickup

        other_user = User.objects.create_user(
            email="other-custom-vendor@example.com",
            password="TestPass123!",
            role=User.Role.VENDOR,
        )
        VendorProfile.objects.create(
            user=other_user,
            business_name="Other Custom Vendor",
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
        )

        with self.assertRaises(ValidationError):
            complete_custom_pickup(
                request_id=self.custom_request.pk,
                vendor_user=other_user,
            )

    def test_reference_image_is_private_and_customer_can_download(self):
        from django.core.files.base import ContentFile
        from rest_framework.test import APIClient

        client = APIClient()
        self.custom_request.reference_image.save(
            "private-api-test.jpg",
            ContentFile(b"private-test-image-content"),
            save=True,
        )
        stored_name = self.custom_request.reference_image.name

        try:
            unrelated_customer = User.objects.create_user(
                email="unrelated-custom-customer@example.com",
                password="TestPass123!",
                role=User.Role.CUSTOMER,
            )

            url = (
                f"/api/custom-design/requests/"
                f"{self.custom_request.pk}/reference-image/"
            )

            client.force_authenticate(user=unrelated_customer)
            denied = client.get(url)
            self.assertEqual(denied.status_code, 404)

            client.force_authenticate(user=self.customer)
            allowed = client.get(url)
            self.assertEqual(allowed.status_code, 200)
            self.assertEqual(
                allowed["Cache-Control"],
                "private, no-store",
            )
            self.assertEqual(
                allowed["X-Content-Type-Options"],
                "nosniff",
            )
            downloaded_content = b"".join(allowed.streaming_content)
            self.assertEqual(
                downloaded_content,
                b"private-test-image-content",
            )
        finally:
            self.custom_request.reference_image.storage.delete(stored_name)

    def test_assigned_vendor_can_download_but_other_vendor_cannot(self):
        from django.core.files.base import ContentFile
        from rest_framework.test import APIClient

        client = APIClient()
        self.custom_request.reference_image.save(
            "vendor-access-test.jpg",
            ContentFile(b"private-vendor-test-image"),
            save=True,
        )
        stored_name = self.custom_request.reference_image.name

        other_user = User.objects.create_user(
            email="unassigned-custom-vendor@example.com",
            password="TestPass123!",
            role=User.Role.VENDOR,
        )
        VendorProfile.objects.create(
            user=other_user,
            business_name="Unassigned Vendor",
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
        )

        url = (
            f"/api/custom-design/requests/"
            f"{self.custom_request.pk}/reference-image/"
        )

        try:
            client.force_authenticate(user=self.vendor_user)
            allowed = client.get(url)
            self.assertEqual(allowed.status_code, 200)
            downloaded_content = b"".join(allowed.streaming_content)
            self.assertEqual(
                downloaded_content,
                b"private-vendor-test-image",
            )

            client.force_authenticate(user=other_user)
            denied = client.get(url)
            self.assertEqual(denied.status_code, 404)
        finally:
            self.custom_request.reference_image.storage.delete(stored_name)
