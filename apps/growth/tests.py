from unittest.mock import patch
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.catalog.models import Category, Product, Variant
from apps.notifications.models import Notification
from apps.orders.models import Order, OrderItem, ReturnRequest
from apps.vendors.models import VendorProfile

from .models import (
    GrowthSettings,
    Referral,
    ReferralProfile,
    ReferralReward,
    TopVendorBadge,
)
from .github_actions import GitHubActionsDispatchError

from .services import (
    create_referral_profile,
    get_top_vendor_candidates,
    process_referral_rewards,
    register_referral,
    set_top_vendor,
)

User = get_user_model()


class GrowthServiceTests(TestCase):
    def setUp(self):
        self.referrer = User.objects.create_user(
            email="referrer@example.com",
            password="TestPassword123!",
        )
        self.referred = User.objects.create_user(
            email="referred@example.com",
            password="TestPassword123!",
        )
        self.admin = User.objects.create_superuser(
            email="growth-admin@example.com",
            password="TestPassword123!",
        )

        self.settings = GrowthSettings.objects.create(
            referral_reward_amount=Decimal("50.00"),
            return_window_days=7,
        )

        self.profile = create_referral_profile(user=self.referrer)
        self.referral = register_referral(
            referred_user=self.referred,
            referral_code=self.profile.code,
        )
        self.reward = ReferralReward.objects.get(referral=self.referral)

        self.vendor_user = User.objects.create_user(
            email="vendor@example.com",
            password="TestPassword123!",
            role=User.Role.VENDOR,
        )
        self.vendor = VendorProfile.objects.create(
            user=self.vendor_user,
            business_name="Growth Test Store",
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
        )

        self.category = Category.objects.create(
            name="Growth Test Category",
            slug="growth-test-category",
        )
        self.product = Product.objects.create(
            vendor=self.vendor,
            category=self.category,
            name="Growth Test Product",
            slug="growth-test-product",
            price=Decimal("100.00"),
            discount_percentage=Decimal("0.00"),
        )
        self.variant = Variant.objects.create(
            product=self.product,
            size="M",
            sku="GROWTH-TEST-M",
            stock=20,
        )

    def create_order(self, *, created_at=None, status=Order.Status.PENDING):
        order = Order.objects.create(
            user=self.referred,
            delivery_method=Order.DeliveryMethod.DELIVERY,
            delivery_address="Dhaka, Bangladesh",
            subtotal=Decimal("100.00"),
            discount_amount=Decimal("0.00"),
            delivery_fee=Decimal("0.00"),
            tip_amount=Decimal("0.00"),
            total_amount=Decimal("100.00"),
            status=status,
        )
        if created_at:
            Order.objects.filter(pk=order.pk).update(created_at=created_at)
            order.refresh_from_db()
        return order

    def create_order_item(
        self,
        order,
        *,
        status=OrderItem.Status.PENDING,
        delivered_at=None,
        sku_suffix="",
    ):
        return OrderItem.objects.create(
            order=order,
            product=self.product,
            variant=self.variant,
            product_name=self.product.name,
            variant_size=self.variant.size,
            quantity=1,
            unit_price=Decimal("100.00"),
            discount_percentage=Decimal("0.00"),
            line_total=Decimal("100.00"),
            status=status,
            delivered_at=delivered_at,
        )

    def test_referral_profile_generates_unique_code(self):
        another_user = User.objects.create_user(
            email="another@example.com",
            password="TestPassword123!",
        )
        another_profile = create_referral_profile(user=another_user)

        self.assertTrue(self.profile.code.startswith("RG"))
        self.assertEqual(len(self.profile.code), 12)
        self.assertNotEqual(self.profile.code, another_profile.code)

    def test_registration_creates_referral_and_reward_snapshot(self):
        self.assertEqual(self.referral.referrer, self.referrer)
        self.assertEqual(self.referral.referred_user, self.referred)
        self.assertEqual(self.reward.beneficiary, self.referrer)
        self.assertEqual(self.reward.amount, Decimal("50.00"))
        self.assertEqual(self.reward.status, ReferralReward.Status.PENDING)

        # Existing referrals retain the reward amount captured at signup.
        self.settings.referral_reward_amount = Decimal("100.00")
        self.settings.save()

        self.reward.refresh_from_db()
        self.assertEqual(self.reward.amount, Decimal("50.00"))

    def test_invalid_referral_code_is_rejected(self):
        another_user = User.objects.create_user(
            email="invalid-referral@example.com",
            password="TestPassword123!",
        )

        with self.assertRaises(ValidationError):
            register_referral(
                referred_user=another_user,
                referral_code="INVALIDCODE",
            )

    def test_self_referral_is_rejected(self):
        with self.assertRaises(ValidationError):
            register_referral(
                referred_user=self.referrer,
                referral_code=self.profile.code,
            )

    def test_duplicate_referral_is_rejected(self):
        with self.assertRaises(ValidationError):
            register_referral(
                referred_user=self.referred,
                referral_code=self.profile.code,
            )

    def test_reward_waits_until_first_order_is_delivered(self):
        now = timezone.now()
        order = self.create_order(created_at=now - timedelta(days=10))
        self.create_order_item(order)

        result = process_referral_rewards(now=now + timedelta(days=20))

        self.reward.refresh_from_db()
        self.assertEqual(result["processed"], 0)
        self.assertEqual(self.reward.status, ReferralReward.Status.PENDING)

    def test_later_delivered_order_cannot_bypass_earlier_pending_order(self):
        now = timezone.now()

        first_order = self.create_order(
            created_at=now - timedelta(days=20),
        )
        self.create_order_item(first_order)

        second_order = self.create_order(
            created_at=now - timedelta(days=10),
            status=Order.Status.DELIVERED,
        )
        self.create_order_item(
            second_order,
            status=OrderItem.Status.DELIVERED,
            delivered_at=now - timedelta(days=9),
        )

        result = process_referral_rewards(now=now)

        self.reward.refresh_from_db()
        self.assertEqual(result["processed"], 0)
        self.assertEqual(self.reward.status, ReferralReward.Status.PENDING)

    def test_cancelled_order_does_not_block_first_qualifying_order(self):
        now = timezone.now()

        cancelled_order = self.create_order(
            created_at=now - timedelta(days=20),
            status=Order.Status.CANCELLED,
        )
        self.create_order_item(
            cancelled_order,
            status=OrderItem.Status.CANCELLED,
        )

        delivered_order = self.create_order(
            created_at=now - timedelta(days=10),
            status=Order.Status.DELIVERED,
        )
        self.create_order_item(
            delivered_order,
            status=OrderItem.Status.DELIVERED,
            delivered_at=now - timedelta(days=8),
        )

        result = process_referral_rewards(now=now)

        self.reward.refresh_from_db()
        self.assertEqual(result["processed"], 1)
        self.assertEqual(self.reward.status, ReferralReward.Status.CREDITED)

    def test_return_window_starts_after_last_item_delivery(self):
        now = timezone.now()
        order = self.create_order(
            created_at=now - timedelta(days=15),
            status=Order.Status.DELIVERED,
        )

        first_delivery = now - timedelta(days=10)
        last_delivery = now - timedelta(days=6)

        self.create_order_item(
            order,
            status=OrderItem.Status.DELIVERED,
            delivered_at=first_delivery,
        )
        self.create_order_item(
            order,
            status=OrderItem.Status.DELIVERED,
            delivered_at=last_delivery,
        )

        before_expiry = last_delivery + timedelta(days=7) - timedelta(seconds=1)
        result = process_referral_rewards(now=before_expiry)

        self.reward.refresh_from_db()
        self.assertEqual(result["processed"], 0)
        self.assertEqual(self.reward.status, ReferralReward.Status.PENDING)
        self.assertEqual(
            self.reward.eligible_at,
            last_delivery + timedelta(days=7),
        )

        at_expiry = last_delivery + timedelta(days=7)
        result = process_referral_rewards(now=at_expiry)

        self.reward.refresh_from_db()
        self.assertEqual(result["processed"], 1)
        self.assertEqual(self.reward.status, ReferralReward.Status.CREDITED)
        self.assertEqual(self.reward.credited_at, at_expiry)

    def test_pending_return_request_blocks_reward(self):
        now = timezone.now()
        order = self.create_order(
            created_at=now - timedelta(days=20),
            status=Order.Status.DELIVERED,
        )
        item = self.create_order_item(
            order,
            status=OrderItem.Status.DELIVERED,
            delivered_at=now - timedelta(days=10),
        )

        ReturnRequest.objects.create(
            order_item=item,
            user=self.referred,
            reason="Testing return restriction",
            status=ReturnRequest.Status.PENDING,
        )

        result = process_referral_rewards(now=now)

        self.reward.refresh_from_db()
        self.assertEqual(result["processed"], 0)
        self.assertEqual(self.reward.status, ReferralReward.Status.PENDING)

    def test_rejected_return_request_does_not_block_reward(self):
        now = timezone.now()
        order = self.create_order(
            created_at=now - timedelta(days=20),
            status=Order.Status.DELIVERED,
        )
        item = self.create_order_item(
            order,
            status=OrderItem.Status.DELIVERED,
            delivered_at=now - timedelta(days=10),
        )

        ReturnRequest.objects.create(
            order_item=item,
            user=self.referred,
            reason="Rejected test return",
            status=ReturnRequest.Status.REJECTED,
        )

        result = process_referral_rewards(now=now)

        self.reward.refresh_from_db()
        self.assertEqual(result["processed"], 1)
        self.assertEqual(self.reward.status, ReferralReward.Status.CREDITED)
        self.assertIn("No customer wallet transfer", self.reward.note)

    def test_reward_processing_is_idempotent(self):
        now = timezone.now()
        order = self.create_order(
            created_at=now - timedelta(days=20),
            status=Order.Status.DELIVERED,
        )
        self.create_order_item(
            order,
            status=OrderItem.Status.DELIVERED,
            delivered_at=now - timedelta(days=10),
        )

        first_result = process_referral_rewards(now=now)
        second_result = process_referral_rewards(now=now + timedelta(days=1))

        self.reward.refresh_from_db()
        self.assertEqual(first_result["processed"], 1)
        self.assertEqual(second_result["processed"], 0)
        self.assertEqual(self.reward.status, ReferralReward.Status.CREDITED)
        self.assertEqual(ReferralReward.objects.count(), 1)

    def test_top_vendor_badge_awards_and_notifies_once(self):
        badge = set_top_vendor(
            vendor_id=self.vendor.pk,
            is_active=True,
            admin_user=self.admin,
        )

        self.assertTrue(badge.is_active)
        self.assertEqual(
            Notification.objects.filter(
                user=self.vendor_user,
                title="Top Vendor badge awarded",
            ).count(),
            1,
        )

        # Repeating the same action must not create another notification.
        set_top_vendor(
            vendor_id=self.vendor.pk,
            is_active=True,
            admin_user=self.admin,
        )

        self.assertEqual(
            Notification.objects.filter(
                user=self.vendor_user,
                title="Top Vendor badge awarded",
            ).count(),
            1,
        )

    def test_top_vendor_badge_removal_notifies_once(self):
        set_top_vendor(
            vendor_id=self.vendor.pk,
            is_active=True,
            admin_user=self.admin,
        )

        badge = set_top_vendor(
            vendor_id=self.vendor.pk,
            is_active=False,
            admin_user=self.admin,
        )

        self.assertFalse(badge.is_active)
        self.assertEqual(
            Notification.objects.filter(
                user=self.vendor_user,
                title="Top Vendor badge removed",
            ).count(),
            1,
        )

        set_top_vendor(
            vendor_id=self.vendor.pk,
            is_active=False,
            admin_user=self.admin,
        )

        self.assertEqual(
            Notification.objects.filter(
                user=self.vendor_user,
                title="Top Vendor badge removed",
            ).count(),
            1,
        )

    def test_unverified_vendor_cannot_receive_top_vendor_badge(self):
        self.vendor.kyc_status = VendorProfile.KYCStatus.PENDING
        self.vendor.save()

        with self.assertRaises(ValidationError):
            set_top_vendor(
                vendor_id=self.vendor.pk,
                is_active=True,
                admin_user=self.admin,
            )

        self.assertFalse(
            TopVendorBadge.objects.filter(vendor=self.vendor).exists()
        )

    def test_top_vendor_candidates_include_sales_and_return_rate(self):
        now = timezone.now()
        order = self.create_order(
            created_at=now - timedelta(days=10),
            status=Order.Status.DELIVERED,
        )
        item = self.create_order_item(
            order,
            status=OrderItem.Status.DELIVERED,
            delivered_at=now - timedelta(days=9),
        )

        candidates = get_top_vendor_candidates()

        candidate = next(
            row for row in candidates
            if row["vendor_id"] == self.vendor.pk
        )

        self.assertEqual(candidate["sales_count"], 1)
        self.assertEqual(candidate["returned_count"], 0)
        self.assertEqual(candidate["return_rate"], Decimal("0.00"))
        self.assertFalse(candidate["is_top_vendor"])

        set_top_vendor(
            vendor_id=self.vendor.pk,
            is_active=True,
            admin_user=self.admin,
        )

        candidates = get_top_vendor_candidates()
        candidate = next(
            row for row in candidates
            if row["vendor_id"] == self.vendor.pk
        )
        self.assertTrue(candidate["is_top_vendor"])


class GrowthAPITests(TestCase):
    def setUp(self):
        from rest_framework.test import APIClient

        self.client = APIClient()
        self.customer = User.objects.create_user(
            email="growth-api-customer@example.com",
            password="TestPassword123!",
        )
        self.admin = User.objects.create_superuser(
            email="growth-api-admin@example.com",
            password="TestPassword123!",
        )
        self.vendor_user = User.objects.create_user(
            email="growth-api-vendor@example.com",
            password="TestPassword123!",
        )
        self.vendor = VendorProfile.objects.create(
            user=self.vendor_user,
            business_name="Growth API Store",
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
        )
        GrowthSettings.objects.create(
            referral_reward_amount=Decimal("50.00"),
            return_window_days=7,
        )

    def test_my_referral_requires_authentication(self):
        response = self.client.get("/api/growth/referral/me/")
        self.assertIn(response.status_code, (401, 403))

    def test_authenticated_user_gets_referral_profile(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.get("/api/growth/referral/me/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["profile"]["code"])
        self.assertEqual(response.data["referrals"], [])
        self.assertEqual(response.data["rewards"], [])

    def test_top_vendor_list_is_public(self):
        TopVendorBadge.objects.create(
            vendor=self.vendor,
            is_active=True,
            assigned_by=self.admin,
        )
        response = self.client.get("/api/growth/top-vendors/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["vendor_id"], self.vendor.pk)

    def test_customer_cannot_access_admin_settings(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.get("/api/growth/admin/settings/")
        self.assertEqual(response.status_code, 403)

    def test_admin_can_update_growth_settings(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            "/api/growth/admin/settings/",
            {"referral_reward_amount": "75.00", "return_window_days": 10},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        settings_obj = GrowthSettings.objects.get()
        self.assertEqual(settings_obj.referral_reward_amount, Decimal("75.00"))
        self.assertEqual(settings_obj.return_window_days, 10)

    def test_admin_settings_reject_invalid_values(self):
        self.client.force_authenticate(user=self.admin)

        negative_reward = self.client.patch(
            "/api/growth/admin/settings/",
            {"referral_reward_amount": "-1.00"},
            format="json",
        )
        zero_window = self.client.patch(
            "/api/growth/admin/settings/",
            {"return_window_days": 0},
            format="json",
        )

        self.assertEqual(negative_reward.status_code, 400)
        self.assertEqual(zero_window.status_code, 400)

    @patch("apps.growth.views.dispatch_referral_rewards_workflow")
    def test_admin_can_access_reward_and_candidate_endpoints(
        self, mock_dispatch
    ):
        mock_dispatch.return_value = "test-referral-request-id"
        self.client.force_authenticate(user=self.admin)

        rewards = self.client.get("/api/growth/admin/referral-rewards/")
        process = self.client.post(
            "/api/growth/admin/process-rewards/", {}, format="json"
        )
        candidates = self.client.get(
            "/api/growth/admin/top-vendor-candidates/"
        )

        self.assertEqual(rewards.status_code, 200)
        self.assertEqual(process.status_code, 202)
        self.assertEqual(process.data["status"], "dispatched")
        self.assertEqual(process.data["task_id"], "test-referral-request-id")
        mock_dispatch.assert_called_once_with()

        self.assertEqual(candidates.status_code, 200)
        self.assertEqual(candidates.data[0]["vendor_id"], self.vendor.pk)


    @patch(
        "apps.growth.views.dispatch_referral_rewards_workflow",
        side_effect=GitHubActionsDispatchError("Dispatch failed"),
    )
    def test_admin_reward_dispatch_failure_returns_503(self, mock_dispatch):
        self.client.force_authenticate(user=self.admin)

        response = self.client.post(
            "/api/growth/admin/process-rewards/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data["status"], "dispatch_failed")
        mock_dispatch.assert_called_once_with()

    def test_admin_can_award_top_vendor_badge(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            f"/api/growth/admin/top-vendors/{self.vendor.pk}/",
            {"is_active": True},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["is_active"])
        self.assertEqual(
            Notification.objects.filter(
                user=self.vendor_user,
                title="Top Vendor badge awarded",
            ).count(),
            1,
        )

    def test_top_vendor_toggle_rejects_invalid_data_and_unknown_vendor(self):
        self.client.force_authenticate(user=self.admin)

        invalid = self.client.post(
            f"/api/growth/admin/top-vendors/{self.vendor.pk}/",
            {"is_active": "invalid"},
            format="json",
        )
        unknown = self.client.post(
            "/api/growth/admin/top-vendors/999999/",
            {"is_active": True},
            format="json",
        )

        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(unknown.status_code, 400)


class GrowthEdgeCaseTests(TestCase):
    def test_initially_inactive_badge_does_not_send_removal_notification(self):
        admin = User.objects.create_superuser(
            email="inactive-badge-admin@example.com",
            password="TestPassword123!",
        )
        vendor_user = User.objects.create_user(
            email="inactive-badge-vendor@example.com",
            password="TestPassword123!",
        )
        vendor = VendorProfile.objects.create(
            user=vendor_user,
            business_name="Initially Inactive Store",
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
        )

        badge = set_top_vendor(
            vendor_id=vendor.pk,
            is_active=False,
            admin_user=admin,
        )

        self.assertFalse(badge.is_active)
        self.assertFalse(
            Notification.objects.filter(
                user=vendor_user,
                title="Top Vendor badge removed",
            ).exists()
        )
