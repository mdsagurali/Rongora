from .services import create_order, update_order_item_status
from django.contrib.auth import get_user_model

from datetime import timedelta
from django.utils import timezone

from rest_framework import status
from rest_framework.test import APITestCase

from .models import Order, OrderItem, ReturnRequest

from decimal import Decimal
from unittest.mock import patch

from rest_framework.exceptions import ValidationError

from apps.vendors.models import VendorProfile
from apps.catalog.models import Category, Product, Variant
from apps.cart.models import Cart, CartItem

from .services import create_order




User = get_user_model()


class OrderAPITests(APITestCase):

    def setUp(self):
        self.customer = User.objects.create_user(
            email="customer@example.com",
            password="TestPassword123!",
        )

        self.other_customer = User.objects.create_user(
            email="other@example.com",
            password="TestPassword123!",
        )

        self.order = Order.objects.create(
            user=self.customer,
            delivery_method=Order.DeliveryMethod.DELIVERY,
            delivery_address="Dhaka, Bangladesh",
            subtotal="1000.00",
            discount_amount="0.00",
            delivery_fee="50.00",
            tip_amount="0.00",
            total_amount="1050.00",
        )

    def test_unauthenticated_user_cannot_access_orders(self):
        response = self.client.get("/api/orders/")

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_customer_can_list_own_orders(self):
        self.client.force_authenticate(user=self.customer)

        response = self.client.get("/api/orders/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_customer_cannot_see_other_customers_orders(self):
        other_customer = get_user_model().objects.create_user(
            email="other-customer@example.com",
            password="TestPassword123!",
            role="customer",
        )

        self.client.force_authenticate(user=other_customer)

        response = self.client.get("/api/orders/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 0)

    def test_customer_can_retrieve_own_order(self):
        self.client.force_authenticate(user=self.customer)

        response = self.client.get(
            f"/api/orders/{self.order.order_number}/"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

    def test_customer_cannot_retrieve_another_customers_order(self):
        other_customer = get_user_model().objects.create_user(
            email="other-customer@example.com",
            password="TestPassword123!",
            role="customer",
        )

        self.client.force_authenticate(user=other_customer)

        response = self.client.get(
            f"/api/orders/{self.order.order_number}/"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_404_NOT_FOUND,
        )


class OrderServiceTests(APITestCase):

    def setUp(self):
        self.customer = User.objects.create_user(
            email="servicecustomer@example.com",
            password="TestPassword123!",
        )

        self.vendor = User.objects.create_user(
            email="servicevendor@example.com",
            password="TestPassword123!",
            role="vendor",
        )

        self.vendor_profile = VendorProfile.objects.create(
            user=self.vendor,
            business_name="Test Showroom",
            application_status="approved",
        )

        self.category = Category.objects.create(
            name="Test Category",
            slug="test-category",
        )

        self.product = Product.objects.create(
            vendor=self.vendor_profile,
            category=self.category,
            name="Test Product",
            slug="test-product",
            description="Test product description",
            price=Decimal("100.00"),
            discount_percentage=Decimal("10.00"),
            is_active=True,
        )

        self.variant = Variant.objects.create(
            product=self.product,
            size="M",
            sku="TEST-M-001",
            stock=10,
        )

        self.cart = Cart.objects.create(user=self.customer)

        self.cart_item = CartItem.objects.create(
            cart=self.cart,
            product=self.product,
            variant=self.variant,
            quantity=2,
        )
        self.client.force_authenticate(user=self.customer)

    def test_order_cannot_be_created_without_payment_verification(self):
        with self.assertRaises(ValidationError):
            create_order(
                user=self.customer,
                delivery_method="delivery",
                delivery_address="Dhaka, Bangladesh",
                payment_verified=False,
            )

        self.assertEqual(Order.objects.count(), 0)

        self.variant.refresh_from_db()
        self.assertEqual(self.variant.stock, 10)

        self.assertEqual(CartItem.objects.filter(cart=self.cart).count(), 1)

    def test_order_creation_reduces_stock_and_clears_cart(self):
        order = create_order(
            user=self.customer,
            delivery_method="delivery",
            delivery_address="Dhaka, Bangladesh",
            delivery_fee=Decimal("50.00"),
            payment_verified=True,
        )

        self.variant.refresh_from_db()

        self.assertEqual(self.variant.stock, 8)
        self.assertEqual(order.items.count(), 1)
        self.assertEqual(order.subtotal, Decimal("180.00"))
        self.assertEqual(order.total_amount, Decimal("230.00"))
        self.assertEqual(CartItem.objects.filter(cart=self.cart).count(), 0)

    def test_order_creation_fails_when_stock_is_insufficient(self):
        self.variant.stock = 1
        self.variant.save(update_fields=["stock"])

        with self.assertRaises(ValidationError):
            create_order(
                user=self.customer,
                delivery_method="delivery",
                delivery_address="Dhaka, Bangladesh",
                payment_verified=True,
            )

        self.assertEqual(Order.objects.count(), 0)

        self.variant.refresh_from_db()
        self.assertEqual(self.variant.stock, 1)

        self.assertEqual(
            CartItem.objects.filter(cart=self.cart).count(),
            1,
        )

    def test_order_item_status_transition(self):
        order = create_order(
            user=self.customer,
            delivery_method="delivery",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        update_order_item_status(
            order_item=order_item,
            new_status="confirmed",
        )

        order_item.refresh_from_db()
        self.assertEqual(
            order_item.status,
            OrderItem.Status.CONFIRMED,
        )

        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)

    def test_invalid_order_item_status_transition_is_rejected(self):
        order = create_order(
            user=self.customer,
            delivery_method="delivery",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        with self.assertRaises(ValidationError):
            update_order_item_status(
                order_item=order_item,
                new_status="delivered",
            )

        order_item.refresh_from_db()
        self.assertEqual(
            order_item.status,
            OrderItem.Status.PENDING,
        )


    def test_delivered_status_records_delivery_timestamp(self):
        order = create_order(
            user=self.customer,
            delivery_method="pickup",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        for new_status in [
            OrderItem.Status.CONFIRMED,
            OrderItem.Status.PROCESSING,
            OrderItem.Status.SHIPPED,
            OrderItem.Status.DELIVERED,
        ]:
            update_order_item_status(
                order_item=order_item,
                new_status=new_status,
            )
            order_item.refresh_from_db()

        self.assertEqual(
            order_item.status,
            OrderItem.Status.DELIVERED,
        )
        self.assertIsNotNone(order_item.delivered_at)


    def test_customer_can_request_return_within_seven_days(self):
        order = create_order(
            user=self.customer,
            delivery_method="pickup",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        for new_status in [
            OrderItem.Status.CONFIRMED,
            OrderItem.Status.PROCESSING,
            OrderItem.Status.SHIPPED,
            OrderItem.Status.DELIVERED,
        ]:
            update_order_item_status(
                order_item=order_item,
                new_status=new_status,
            )

        response = self.client.post(
            "/api/orders/returns/",
            {
                "order_item": order_item.pk,
                "reason": "Product size does not fit.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            ReturnRequest.objects.count(),
            1,
        )

    def test_customer_cannot_request_return_after_seven_days(self):
        order = create_order(
            user=self.customer,
            delivery_method="pickup",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        for new_status in [
            OrderItem.Status.CONFIRMED,
            OrderItem.Status.PROCESSING,
            OrderItem.Status.SHIPPED,
            OrderItem.Status.DELIVERED,
        ]:
            update_order_item_status(
                order_item=order_item,
                new_status=new_status,
            )

        order_item.delivered_at = timezone.now() - timedelta(days=8)
        order_item.save(update_fields=["delivered_at"])

        response = self.client.post(
            "/api/orders/returns/",
            {
                "order_item": order_item.pk,
                "reason": "Product size does not fit.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ReturnRequest.objects.count(), 0)

    def test_return_request_rejected_for_undelivered_item(self):
        order = create_order(
            user=self.customer,
            delivery_method="delivery",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        response = self.client.post(
            "/api/orders/returns/",
            {
                "order_item": order_item.pk,
                "reason": "Product issue.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ReturnRequest.objects.count(), 0)

    def test_duplicate_return_request_is_rejected(self):
        order = create_order(
            user=self.customer,
            delivery_method="pickup",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        for new_status in [
            OrderItem.Status.CONFIRMED,
            OrderItem.Status.PROCESSING,
            OrderItem.Status.SHIPPED,
            OrderItem.Status.DELIVERED,
        ]:
            update_order_item_status(
                order_item=order_item,
                new_status=new_status,
            )

        payload = {
            "order_item": order_item.pk,
            "reason": "Product issue.",
        }

        first_response = self.client.post(
            "/api/orders/returns/",
            payload,
            format="json",
        )

        second_response = self.client.post(
            "/api/orders/returns/",
            payload,
            format="json",
        )

        self.assertEqual(first_response.status_code, 201)
        self.assertEqual(second_response.status_code, 400)
        self.assertEqual(ReturnRequest.objects.count(), 1)

    def test_order_total_calculation_with_tip_and_delivery_fee(self):
        order = create_order(
            user=self.customer,
            delivery_method="delivery",
            delivery_address="Dhaka, Bangladesh",
            delivery_fee=Decimal("60.00"),
            tip_amount=Decimal("20.00"),
            payment_verified=True,
        )

        self.assertEqual(order.subtotal, Decimal("180.00"))
        self.assertEqual(order.delivery_fee, Decimal("60.00"))
        self.assertEqual(order.tip_amount, Decimal("20.00"))
        self.assertEqual(order.total_amount, Decimal("260.00"))


    def test_vendor_can_see_own_order_items(self):
        order = create_order(
            user=self.customer,
            delivery_method="delivery",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        self.client.force_authenticate(user=self.vendor)

        response = self.client.get("/api/orders/vendor/items/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(
            response.data[0]["id"],
            order.items.first().id,
        )

    def test_vendor_can_update_own_order_item_status(self):
        order = create_order(
            user=self.customer,
            delivery_method="delivery",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        self.client.force_authenticate(user=self.vendor)

        response = self.client.patch(
            f"/api/orders/vendor/items/{order_item.pk}/status/",
            {"status": "confirmed"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)

        order_item.refresh_from_db()
        self.assertEqual(
            order_item.status,
            OrderItem.Status.CONFIRMED,
        )

    def test_other_vendor_cannot_update_order_item(self):
        order = create_order(
            user=self.customer,
            delivery_method="delivery",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        another_vendor = User.objects.create_user(
            email="another-vendor@example.com",
            password="TestPassword123!",
            role="vendor",
        )

        self.client.force_authenticate(user=another_vendor)

        response = self.client.patch(
            f"/api/orders/vendor/items/{order_item.pk}/status/",
            {"status": "confirmed"},
            format="json",
        )

        self.assertEqual(response.status_code, 403)

        order_item.refresh_from_db()
        self.assertEqual(
            order_item.status,
            OrderItem.Status.PENDING,
        )

    def test_cancelling_order_item_restores_stock(self):
        order = create_order(
            user=self.customer,
            delivery_method="delivery",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        variant = order_item.variant
        variant.refresh_from_db()

        self.assertEqual(variant.stock, 8)

        update_order_item_status(
            order_item=order_item,
            new_status=OrderItem.Status.CANCELLED,
        )

        variant.refresh_from_db()

        self.assertEqual(variant.stock, 10)

        order_item.refresh_from_db()
        self.assertEqual(
            order_item.status,
            OrderItem.Status.CANCELLED,
        )

    def test_cannot_cancel_same_order_item_twice(self):
        order = create_order(
            user=self.customer,
            delivery_method="delivery",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        update_order_item_status(
            order_item=order_item,
            new_status=OrderItem.Status.CANCELLED,
        )

        with self.assertRaises(ValidationError):
            update_order_item_status(
                order_item=order_item,
                new_status=OrderItem.Status.CANCELLED,
            )

        order_item.variant.refresh_from_db()

        self.assertEqual(order_item.variant.stock, 10)

    def test_customer_cannot_return_another_customers_order_item(self):
        order = create_order(
            user=self.customer,
            delivery_method="pickup",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )

        order_item = order.items.first()

        update_order_item_status(
            order_item=order_item,
            new_status=OrderItem.Status.CONFIRMED,
        )
        update_order_item_status(
            order_item=order_item,
            new_status=OrderItem.Status.PROCESSING,
        )
        update_order_item_status(
            order_item=order_item,
            new_status=OrderItem.Status.SHIPPED,
        )
        update_order_item_status(
            order_item=order_item,
            new_status=OrderItem.Status.DELIVERED,
        )

        other_customer = User.objects.create_user(
            email="another-customer@example.com",
            password="TestPassword123!",
            role="customer",
        )

        self.client.force_authenticate(user=other_customer)

        response = self.client.post(
            "/api/orders/returns/",
            {
                "order_item": order_item.pk,
                "reason": "Wrong customer",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)




    def _create_return_request_for_workflow(self):
        order = create_order(
            user=self.customer,
            delivery_method="pickup",
            delivery_address="Dhaka, Bangladesh",
            payment_verified=True,
        )
        order_item = order.items.first()

        for new_status in (
            OrderItem.Status.CONFIRMED,
            OrderItem.Status.PROCESSING,
            OrderItem.Status.SHIPPED,
            OrderItem.Status.DELIVERED,
        ):
            update_order_item_status(
                order_item=order_item,
                new_status=new_status,
            )

        response = self.client.post(
            "/api/orders/returns/",
            {
                "order_item": order_item.pk,
                "reason": "Return workflow test.",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        return ReturnRequest.objects.get(pk=response.data["id"])

    def _create_return_admin(self):
        return User.objects.create_user(
            email="return-admin@example.com",
            password="TestPassword123!",
            role=User.Role.ADMIN,
            is_staff=True,
        )

    def test_admin_can_approve_receive_and_complete_return(self):
        return_request = self._create_return_request_for_workflow()
        admin = self._create_return_admin()
        self.client.force_authenticate(user=admin)

        review_response = self.client.post(
            f"/api/orders/returns/{return_request.pk}/review/",
            {"decision": "approved"},
            format="json",
        )
        self.assertEqual(review_response.status_code, status.HTTP_200_OK)

        return_request.refresh_from_db()
        self.assertEqual(return_request.status, ReturnRequest.Status.APPROVED)
        self.assertEqual(return_request.reviewed_by, admin)
        self.assertIsNotNone(return_request.reviewed_at)

        receive_response = self.client.post(
            f"/api/orders/returns/{return_request.pk}/receive/",
        )
        self.assertEqual(receive_response.status_code, status.HTTP_200_OK)

        return_request.refresh_from_db()
        self.assertEqual(return_request.status, ReturnRequest.Status.RECEIVED)
        self.assertEqual(return_request.received_by, admin)
        self.assertIsNotNone(return_request.received_at)

        with patch(
            "apps.wallet.services.reverse_vendor_earning",
            return_value={"created": False, "no_earning": True},
        ) as reversal:
            complete_response = self.client.post(
                f"/api/orders/returns/{return_request.pk}/complete/",
            )

        self.assertEqual(complete_response.status_code, status.HTTP_200_OK)
        reversal.assert_called_once()

        return_request.refresh_from_db()
        self.assertEqual(return_request.status, ReturnRequest.Status.COMPLETED)
        self.assertEqual(return_request.completed_by, admin)
        self.assertIsNotNone(return_request.completed_at)

    def test_return_completion_rolls_back_if_wallet_reversal_fails(self):
        return_request = self._create_return_request_for_workflow()
        admin = self._create_return_admin()
        self.client.force_authenticate(user=admin)

        self.client.post(
            f"/api/orders/returns/{return_request.pk}/review/",
            {"decision": "approved"},
            format="json",
        )
        self.client.post(
            f"/api/orders/returns/{return_request.pk}/receive/",
        )

        return_request.refresh_from_db()
        self.assertEqual(return_request.status, ReturnRequest.Status.RECEIVED)

        with patch(
            "apps.wallet.services.reverse_vendor_earning",
            side_effect=ValidationError("Simulated ledger failure."),
        ):
            response = self.client.post(
                f"/api/orders/returns/{return_request.pk}/complete/",
            )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        return_request.refresh_from_db()
        self.assertEqual(return_request.status, ReturnRequest.Status.RECEIVED)
        self.assertIsNone(return_request.completed_at)
        self.assertIsNone(return_request.completed_by_id)

    def test_support_staff_cannot_review_return_requests(self):
        return_request = self._create_return_request_for_workflow()

        support_staff = User.objects.create_user(
            email="return-support@example.com",
            password="TestPassword123!",
            role=User.Role.TECH_SUPPORT,
            is_staff=True,
        )
        self.client.force_authenticate(user=support_staff)

        response = self.client.post(
            f"/api/orders/returns/{return_request.pk}/review/",
            {"decision": "approved"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        return_request.refresh_from_db()
        self.assertEqual(return_request.status, ReturnRequest.Status.PENDING)

    def test_rejected_return_allows_customer_to_submit_new_request(self):
        return_request = self._create_return_request_for_workflow()
        admin = self._create_return_admin()
        self.client.force_authenticate(user=admin)

        response = self.client.post(
            f"/api/orders/returns/{return_request.pk}/review/",
            {"decision": "rejected"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        return_request.refresh_from_db()
        self.assertEqual(return_request.status, ReturnRequest.Status.REJECTED)

        self.client.force_authenticate(user=self.customer)
        retry_response = self.client.post(
            "/api/orders/returns/",
            {
                "order_item": return_request.order_item_id,
                "reason": "Submitting a new request after rejection.",
            },
            format="json",
        )

        self.assertEqual(retry_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            ReturnRequest.objects.filter(
                order_item_id=return_request.order_item_id
            ).count(),
            2,
        )
