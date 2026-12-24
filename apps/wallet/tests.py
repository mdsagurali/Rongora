from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient


from apps.catalog.models import Category, Product, Variant
from apps.core.models import SiteSetting
from apps.orders.models import Order, OrderItem, ReturnRequest
from apps.vendors.models import VendorProfile


from .models import LedgerEntry, Withdrawal, Statement
from .services import (
    create_vendor_earning,
    create_withdrawal_request,
    get_item_financial_breakdown,
    get_vendor_balance,
    generate_vendor_statement,
    reverse_vendor_earning,
    review_withdrawal,
    mark_withdrawal_paid,
)


User = get_user_model()


class WalletServiceTests(TestCase):

    def setUp(self):
        self.customer = User.objects.create_user(
            email="walletcustomer@example.com",
            password="TestPassword123!",
        )

        self.vendor_user = User.objects.create_user(
            email="walletvendor@example.com",
            password="TestPassword123!",
            role="vendor",
        )

        self.vendor = VendorProfile.objects.create(
            user=self.vendor_user,
            business_name="Wallet Test Vendor",
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
        )

        self.category = Category.objects.create(
            name="Wallet Category",
            slug="wallet-category",
        )

        self.product = Product.objects.create(
            vendor=self.vendor,
            category=self.category,
            name="Wallet Product",
            slug="wallet-product",
            description="Wallet test product",
            price=Decimal("100.00"),
            discount_percentage=Decimal("0.00"),
            is_active=True,
        )

        self.variant = Variant.objects.create(
            product=self.product,
            size="M",
            sku="WALLET-M-001",
            stock=100,
        )

        self.order = Order.objects.create(
            user=self.customer,
            delivery_method=Order.DeliveryMethod.DELIVERY,
            delivery_address="Dhaka, Bangladesh",
            subtotal=Decimal("100.00"),
            discount_amount=Decimal("0.00"),
            delivery_fee=Decimal("50.00"),
            tip_amount=Decimal("10.00"),
            total_amount=Decimal("160.00"),
        )

        self.item = self.create_item(
            line_total=Decimal("100.00"),
            unit_price=Decimal("100.00"),
        )

        SiteSetting.objects.create(
            commission_percentage=Decimal("5.00"),
            payout_hold_hours=36,
            return_window_days=7,
        )

    def create_item(self, *, line_total, unit_price):
        return OrderItem.objects.create(
            order=self.order,
            product=self.product,
            variant=self.variant,
            product_name=self.product.name,
            variant_size=self.variant.size,
            quantity=1,
            unit_price=unit_price,
            discount_percentage=Decimal("0.00"),
            line_total=line_total,
            status=OrderItem.Status.DELIVERED,
            delivered_at=timezone.now(),
        )

    def create_ledger_entry(self, entry_type, amount, **kwargs):
        return LedgerEntry.objects.create(
            vendor=self.vendor,
            entry_type=entry_type,
            amount=Decimal(amount),
            **kwargs,
        )

    def test_commission_and_vendor_earning_are_calculated_correctly(self):
        result = get_item_financial_breakdown(self.item)

        self.assertEqual(result["eligible_amount"], Decimal("100.00"))
        self.assertEqual(result["commission"], Decimal("5.00"))
        self.assertEqual(result["vendor_earning"], Decimal("95.00"))

    def test_delivery_fee_and_tip_are_excluded_from_commission(self):
        result = get_item_financial_breakdown(self.item)

        self.assertEqual(result["eligible_amount"], Decimal("100.00"))
        self.assertNotEqual(result["eligible_amount"], self.order.total_amount)

    def test_coupon_discount_is_allocated_proportionally(self):
        second_item = self.create_item(
            line_total=Decimal("200.00"),
            unit_price=Decimal("200.00"),
        )

        self.order.subtotal = Decimal("300.00")
        self.order.discount_amount = Decimal("30.00")
        self.order.total_amount = Decimal("330.00")
        self.order.save()

        first_result = get_item_financial_breakdown(self.item)
        second_result = get_item_financial_breakdown(second_item)

        self.assertEqual(
            first_result["eligible_amount"],
            Decimal("90.00"),
        )
        self.assertEqual(
            second_result["eligible_amount"],
            Decimal("180.00"),
        )
        self.assertEqual(
            first_result["eligible_amount"]
            + second_result["eligible_amount"],
            Decimal("270.00"),
        )

    def test_delivered_item_creates_vendor_credit_and_commission(self):
        result = create_vendor_earning(order_item=self.item)

        self.assertTrue(result["created"])

        sale_credit = LedgerEntry.objects.get(
            order_item=self.item,
            entry_type=LedgerEntry.EntryType.SALE_CREDIT,
        )
        commission = LedgerEntry.objects.get(
            order_item=self.item,
            entry_type=LedgerEntry.EntryType.COMMISSION,
        )

        self.assertEqual(sale_credit.amount, Decimal("95.00"))
        self.assertEqual(commission.amount, Decimal("5.00"))

    def test_earning_is_not_created_twice(self):
        first_result = create_vendor_earning(order_item=self.item)
        second_result = create_vendor_earning(order_item=self.item)

        self.assertTrue(first_result["created"])
        self.assertFalse(second_result["created"])

        self.assertEqual(
            LedgerEntry.objects.filter(
                order_item=self.item,
                entry_type=LedgerEntry.EntryType.SALE_CREDIT,
            ).count(),
            1,
        )

    def test_earning_is_unavailable_before_36_hour_hold_expires(self):
        create_vendor_earning(order_item=self.item)

        balance = get_vendor_balance(
            vendor=self.vendor,
            at=self.item.delivered_at + timedelta(hours=35),
        )

        self.assertEqual(
            balance["available_balance"],
            Decimal("0.00"),
        )

    def test_earning_becomes_available_after_36_hour_hold(self):
        create_vendor_earning(order_item=self.item)

        balance = get_vendor_balance(
            vendor=self.vendor,
            at=self.item.delivered_at + timedelta(hours=36),
        )

        self.assertEqual(
            balance["available_balance"],
            Decimal("95.00"),
        )

    def test_negative_balance_is_offset_by_future_earnings(self):
        now = timezone.now()

        self.create_ledger_entry(
            LedgerEntry.EntryType.SALE_CREDIT,
            "100.00",
            available_at=now - timedelta(hours=48),
        )

        self.create_ledger_entry(
            LedgerEntry.EntryType.RETURN_DEBIT,
            "150.00",
        )

        self.create_ledger_entry(
            LedgerEntry.EntryType.SALE_CREDIT,
            "100.00",
            available_at=now - timedelta(hours=1),
        )

        balance = get_vendor_balance(
            vendor=self.vendor,
            at=now,
        )

        self.assertEqual(balance["total_balance"], Decimal("50.00"))
        self.assertEqual(balance["available_balance"], Decimal("50.00"))

    def test_withdrawal_request_reserves_available_balance(self):
        now = timezone.now()

        self.create_ledger_entry(
            LedgerEntry.EntryType.SALE_CREDIT,
            "95.00",
            available_at=now - timedelta(hours=48),
        )

        withdrawal = create_withdrawal_request(
            vendor=self.vendor,
            amount=Decimal("40.00"),
        )

        balance = get_vendor_balance(vendor=self.vendor)

        self.assertEqual(withdrawal.status, Withdrawal.Status.PENDING)
        self.assertEqual(balance["pending_withdrawals"], Decimal("40.00"))
        self.assertEqual(balance["available_balance"], Decimal("55.00"))

    def test_withdrawal_cannot_exceed_available_balance(self):
        now = timezone.now()

        self.create_ledger_entry(
            LedgerEntry.EntryType.SALE_CREDIT,
            "95.00",
            available_at=now - timedelta(hours=48),
        )

        with self.assertRaises(ValidationError):
            create_withdrawal_request(
                vendor=self.vendor,
                amount=Decimal("100.00"),
            )

        self.assertEqual(Withdrawal.objects.count(), 0)

    def test_completed_return_reverses_vendor_earning_and_commission(self):
        create_vendor_earning(order_item=self.item)

        return_request = ReturnRequest.objects.create(
            order_item=self.item,
            user=self.customer,
            reason="Product return test",
            status=ReturnRequest.Status.COMPLETED,
        )

        result = reverse_vendor_earning(
            return_request=return_request,
        )

        self.assertTrue(result["created"])
        self.assertEqual(
            result["return_debit"].amount,
            Decimal("95.00"),
        )
        self.assertEqual(
            result["commission_reversal"].amount,
            Decimal("5.00"),
        )

        balance = get_vendor_balance(vendor=self.vendor)

        self.assertEqual(balance["total_balance"], Decimal("0.00"))

    def test_return_reversal_is_idempotent(self):
        create_vendor_earning(order_item=self.item)

        return_request = ReturnRequest.objects.create(
            order_item=self.item,
            user=self.customer,
            reason="Duplicate reversal test",
            status=ReturnRequest.Status.COMPLETED,
        )

        first_result = reverse_vendor_earning(
            return_request=return_request,
        )
        second_result = reverse_vendor_earning(
            return_request=return_request,
        )

        self.assertTrue(first_result["created"])
        self.assertFalse(second_result["created"])

        self.assertEqual(
            LedgerEntry.objects.filter(
                return_request=return_request,
                entry_type=LedgerEntry.EntryType.RETURN_DEBIT,
            ).count(),
            1,
        )


    def test_return_reversal_is_idempotent_with_100_percent_commission(self):
        setting = SiteSetting.objects.first()
        setting.commission_percentage = Decimal("100.00")
        setting.save(update_fields=["commission_percentage"])

        create_vendor_earning(order_item=self.item)

        self.assertFalse(
            LedgerEntry.objects.filter(
                order_item=self.item,
                entry_type=LedgerEntry.EntryType.SALE_CREDIT,
            ).exists()
        )

        return_request = ReturnRequest.objects.create(
            order_item=self.item,
            user=self.customer,
            reason="100 percent commission return",
            status=ReturnRequest.Status.COMPLETED,
        )

        first = reverse_vendor_earning(return_request=return_request)
        second = reverse_vendor_earning(return_request=return_request)

        self.assertTrue(first["created"])
        self.assertIsNone(first["return_debit"])
        self.assertIsNotNone(first["commission_reversal"])
        self.assertFalse(second["created"])

    def test_return_reversal_is_idempotent_with_zero_percent_commission(self):
        setting = SiteSetting.objects.first()
        setting.commission_percentage = Decimal("0.00")
        setting.save(update_fields=["commission_percentage"])

        create_vendor_earning(order_item=self.item)

        self.assertFalse(
            LedgerEntry.objects.filter(
                order_item=self.item,
                entry_type=LedgerEntry.EntryType.COMMISSION,
            ).exists()
        )

        return_request = ReturnRequest.objects.create(
            order_item=self.item,
            user=self.customer,
            reason="Zero percent commission return",
            status=ReturnRequest.Status.COMPLETED,
        )

        first = reverse_vendor_earning(return_request=return_request)
        second = reverse_vendor_earning(return_request=return_request)

        self.assertTrue(first["created"])
        self.assertIsNotNone(first["return_debit"])
        self.assertIsNone(first["commission_reversal"])
        self.assertFalse(second["created"])

    def test_invalid_commission_setting_is_rejected(self):
        setting = SiteSetting.objects.first()
        setting.commission_percentage = Decimal("100.01")
        setting.save(update_fields=["commission_percentage"])

        with self.assertRaises(ValidationError):
            get_item_financial_breakdown(self.item)


    def create_wallet_admin(self, *, is_active=True):
        return User.objects.create_user(
            email=f"walletadmin{is_active}@example.com",
            password="TestPassword123!",
            role="admin",
            is_staff=True,
            is_active=is_active,
        )

    def create_approved_withdrawal(self):
        now = timezone.now()
        self.create_ledger_entry(
            LedgerEntry.EntryType.SALE_CREDIT,
            "95.00",
            available_at=now - timedelta(hours=48),
        )
        return create_withdrawal_request(
            vendor=self.vendor,
            amount=Decimal("50.00"),
        )

    def test_manual_payout_requires_reference_and_records_ledger_debit(self):
        admin = self.create_wallet_admin()
        withdrawal = self.create_approved_withdrawal()

        review_withdrawal(
            withdrawal=withdrawal,
            reviewer=admin,
            approve=True,
        )
        withdrawal.refresh_from_db()
        self.assertEqual(withdrawal.status, Withdrawal.Status.APPROVED)

        with self.assertRaises(ValidationError):
            mark_withdrawal_paid(
                withdrawal=withdrawal,
                reviewer=admin,
                payout_reference="   ",
            )

        withdrawal.refresh_from_db()
        self.assertEqual(withdrawal.status, Withdrawal.Status.APPROVED)
        self.assertFalse(
            LedgerEntry.objects.filter(
                withdrawal=withdrawal,
                entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
            ).exists()
        )

        paid = mark_withdrawal_paid(
            withdrawal=withdrawal,
            reviewer=admin,
            payout_reference="BKASH-TXN-20261223-001",
        )

        self.assertEqual(paid.status, Withdrawal.Status.PAID)
        self.assertEqual(
            paid.payout_reference,
            "BKASH-TXN-20261223-001",
        )
        self.assertIsNotNone(paid.paid_at)

        debit = LedgerEntry.objects.get(
            withdrawal=withdrawal,
            entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
        )
        self.assertEqual(debit.amount, Decimal("50.00"))
        self.assertEqual(
            LedgerEntry.objects.filter(
                withdrawal=withdrawal,
                entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
            ).count(),
            1,
        )

        with self.assertRaises(ValidationError):
            mark_withdrawal_paid(
                withdrawal=withdrawal,
                reviewer=admin,
                payout_reference="BKASH-TXN-DUPLICATE",
            )

        self.assertEqual(
            LedgerEntry.objects.filter(
                withdrawal=withdrawal,
                entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
            ).count(),
            1,
        )

    def test_inactive_admin_cannot_review_or_pay_withdrawal(self):
        inactive_admin = self.create_wallet_admin(is_active=False)
        withdrawal = self.create_approved_withdrawal()

        with self.assertRaises(ValidationError):
            review_withdrawal(
                withdrawal=withdrawal,
                reviewer=inactive_admin,
                approve=True,
            )

        admin = self.create_wallet_admin(is_active=True)
        review_withdrawal(
            withdrawal=withdrawal,
            reviewer=admin,
            approve=True,
        )

        with self.assertRaises(ValidationError):
            mark_withdrawal_paid(
                withdrawal=withdrawal,
                reviewer=inactive_admin,
                payout_reference="BANK-TXN-001",
            )

        withdrawal.refresh_from_db()
        self.assertEqual(withdrawal.status, Withdrawal.Status.APPROVED)
        self.assertFalse(
            LedgerEntry.objects.filter(
                withdrawal=withdrawal,
                entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
            ).exists()
        )

    def test_admin_payout_api_requires_reference_and_prevents_duplicate_payment(self):
        admin = self.create_wallet_admin()
        withdrawal = self.create_approved_withdrawal()

        review_withdrawal(
            withdrawal=withdrawal,
            reviewer=admin,
            approve=True,
        )

        client = APIClient()
        client.force_authenticate(user=admin)

        url = reverse(
            "wallet-admin-withdrawal-pay",
            kwargs={"pk": withdrawal.pk},
        )

        missing_reference = client.post(url, {}, format="json")
        self.assertEqual(missing_reference.status_code, 400)

        blank_reference = client.post(
            url,
            {"payout_reference": "   "},
            format="json",
        )
        self.assertEqual(blank_reference.status_code, 400)

        response = client.post(
            url,
            {"payout_reference": "BKASH-API-TXN-001"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], Withdrawal.Status.PAID)
        self.assertEqual(
            response.data["payout_reference"],
            "BKASH-API-TXN-001",
        )

        duplicate = client.post(
            url,
            {"payout_reference": "BKASH-API-TXN-002"},
            format="json",
        )
        self.assertEqual(duplicate.status_code, 400)

        self.assertEqual(
            LedgerEntry.objects.filter(
                withdrawal=withdrawal,
                entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
            ).count(),
            1,
        )

    def test_admin_wallet_api_rejects_inactive_and_non_admin_staff(self):
        withdrawal = self.create_approved_withdrawal()

        inactive_admin = self.create_wallet_admin(is_active=False)
        manager = User.objects.create_user(
            email="walletmanager@example.com",
            password="TestPassword123!",
            role="manager",
            is_staff=True,
            is_active=True,
        )

        url = reverse(
            "wallet-admin-withdrawal-pay",
            kwargs={"pk": withdrawal.pk},
        )

        client = APIClient()

        for user in (inactive_admin, manager):
            client.force_authenticate(user=user)
            response = client.post(
                url,
                {"payout_reference": "BANK-TXN-001"},
                format="json",
            )
            self.assertEqual(response.status_code, 403)

        withdrawal.refresh_from_db()
        self.assertEqual(withdrawal.status, Withdrawal.Status.PENDING)
        self.assertFalse(
            LedgerEntry.objects.filter(
                withdrawal=withdrawal,
                entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
            ).exists()
        )

    def test_vendor_cannot_access_another_vendors_withdrawal(self):
        withdrawal = self.create_approved_withdrawal()

        another_vendor_user = User.objects.create_user(
            email="anotherwalletvendor@example.com",
            password="TestPassword123!",
            role="vendor",
        )
        VendorProfile.objects.create(
            user=another_vendor_user,
            business_name="Another Wallet Vendor",
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
        )

        client = APIClient()
        client.force_authenticate(user=another_vendor_user)

        detail_url = reverse(
            "wallet-withdrawal-detail",
            kwargs={"pk": withdrawal.pk},
        )
        response = client.get(detail_url)
        self.assertEqual(response.status_code, 404)

        admin_list_url = reverse("wallet-admin-withdrawals")
        response = client.get(admin_list_url)
        self.assertEqual(response.status_code, 403)

    def test_vendor_statement_api_only_returns_own_statements(self):
        another_user = User.objects.create_user(
            email="otherstatementvendor@example.com",
            password="TestPassword123!",
            role="vendor",
        )
        another_vendor = VendorProfile.objects.create(
            user=another_user,
            business_name="Other Statement Vendor",
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
        )

        own_statement = Statement.objects.create(
            vendor=self.vendor,
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 30),
            sales_earnings=Decimal("100.00"),
            closing_balance=Decimal("95.00"),
        )
        other_statement = Statement.objects.create(
            vendor=another_vendor,
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 30),
            sales_earnings=Decimal("500.00"),
            closing_balance=Decimal("475.00"),
        )

        client = APIClient()
        client.force_authenticate(user=self.vendor_user)

        response = client.get(reverse("wallet-statements"))

        self.assertEqual(response.status_code, 200)

        payload = response.data
        if isinstance(payload, dict) and "results" in payload:
            payload = payload["results"]

        returned_ids = {item["id"] for item in payload}
        self.assertIn(own_statement.pk, returned_ids)
        self.assertNotIn(other_statement.pk, returned_ids)

        returned_vendor_names = {
            item["vendor_name"] for item in payload
        }
        self.assertEqual(returned_vendor_names, {self.vendor.business_name})

    def test_non_vendor_and_anonymous_cannot_access_statements(self):
        url = reverse("wallet-statements")

        client = APIClient()
        client.force_authenticate(user=self.customer)
        response = client.get(url)
        self.assertEqual(response.status_code, 403)

        client.force_authenticate(user=None)
        response = client.get(url)
        self.assertEqual(response.status_code, 401)

    def test_statement_uses_dhaka_calendar_month_boundaries(self):
        utc = ZoneInfo("UTC")

        # Dhaka November starts at 2026-10-31 18:00 UTC.
        before_start = self.create_ledger_entry(
            LedgerEntry.EntryType.SALE_CREDIT,
            "10.00",
        )
        at_start = self.create_ledger_entry(
            LedgerEntry.EntryType.SALE_CREDIT,
            "20.00",
        )
        before_end = self.create_ledger_entry(
            LedgerEntry.EntryType.SALE_CREDIT,
            "30.00",
        )
        at_end = self.create_ledger_entry(
            LedgerEntry.EntryType.SALE_CREDIT,
            "40.00",
        )

        LedgerEntry.objects.filter(pk=before_start.pk).update(
            created_at=datetime(2026, 10, 31, 17, 59, 59, tzinfo=utc),
        )
        LedgerEntry.objects.filter(pk=at_start.pk).update(
            created_at=datetime(2026, 10, 31, 18, 0, 0, tzinfo=utc),
        )
        LedgerEntry.objects.filter(pk=before_end.pk).update(
            created_at=datetime(2026, 11, 30, 17, 59, 59, tzinfo=utc),
        )
        LedgerEntry.objects.filter(pk=at_end.pk).update(
            created_at=datetime(2026, 11, 30, 18, 0, 0, tzinfo=utc),
        )

        result = generate_vendor_statement(
            vendor=self.vendor,
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 30),
        )

        statement = result["statement"]

        # Before the Dhaka month belongs to opening balance.
        self.assertEqual(statement.opening_balance, Decimal("10.00"))

        # Start boundary and final second are included.
        self.assertEqual(statement.sales_earnings, Decimal("50.00"))

        # The next month's exact first moment is excluded.
        self.assertEqual(statement.closing_balance, Decimal("60.00"))

    def test_statement_records_gross_sales_commission_and_return(self):
        create_vendor_earning(order_item=self.item)

        return_request = ReturnRequest.objects.create(
            order_item=self.item,
            user=self.customer,
            reason="Statement return",
            status=ReturnRequest.Status.COMPLETED,
        )
        reverse_vendor_earning(return_request=return_request)

        today = timezone.localdate()
        result = generate_vendor_statement(
            vendor=self.vendor,
            period_start=today,
            period_end=today,
        )

        statement = result["statement"]
        self.assertTrue(result["created"])
        self.assertEqual(statement.opening_balance, Decimal("0.00"))
        self.assertEqual(statement.sales_earnings, Decimal("100.00"))
        self.assertEqual(statement.commission_deducted, Decimal("5.00"))
        self.assertEqual(statement.commission_reversed, Decimal("5.00"))
        self.assertEqual(statement.return_deductions, Decimal("95.00"))
        self.assertEqual(statement.closing_balance, Decimal("0.00"))

    def test_statement_generation_is_idempotent(self):
        today = timezone.localdate()

        first = generate_vendor_statement(
            vendor=self.vendor,
            period_start=today,
            period_end=today,
        )
        second = generate_vendor_statement(
            vendor=self.vendor,
            period_start=today,
            period_end=today,
        )

        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(Statement.objects.filter(vendor=self.vendor).count(), 1)

    def test_statement_rejects_invalid_period(self):
        today = timezone.localdate()

        with self.assertRaises(ValidationError):
            generate_vendor_statement(
                vendor=self.vendor,
                period_start=today,
                period_end=today - timedelta(days=1),
            )
