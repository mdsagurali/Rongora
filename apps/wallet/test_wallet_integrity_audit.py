from datetime import date
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from apps.wallet.models import LedgerEntry, Withdrawal
from apps.wallet.services import generate_vendor_statement


class WalletIntegrityAuditTests(TestCase):
    def setUp(self):
        # Reuse the established wallet fixture without inheriting its tests.
        from apps.wallet.tests import WalletServiceTests

        self.create_item = WalletServiceTests.create_item.__get__(self)
        WalletServiceTests.setUp(self)

    def run_audit(self):
        output = StringIO()
        call_command("audit_wallet_integrity", stdout=output)
        return output.getvalue()

    def test_valid_ledger_and_statement_pass_audit(self):
        LedgerEntry.objects.create(
            vendor=self.vendor,
            entry_type=LedgerEntry.EntryType.SALE_CREDIT,
            amount="95.00",
            order_item=self.item,
            available_at=timezone.now(),
        )
        LedgerEntry.objects.create(
            vendor=self.vendor,
            entry_type=LedgerEntry.EntryType.COMMISSION,
            amount="5.00",
            order_item=self.item,
        )

        today = timezone.localdate()
        generate_vendor_statement(
            vendor=self.vendor,
            period_start=today,
            period_end=today,
        )

        output = self.run_audit()

        self.assertIn("Ledger entries checked: 2", output)
        self.assertIn("Statements checked:     1", output)
        self.assertIn("Total issues found:     0", output)

    def test_paid_withdrawal_without_debit_is_reported(self):
        now = timezone.now()
        Withdrawal.objects.create(
            vendor=self.vendor,
            amount="25.00",
            status=Withdrawal.Status.PAID,
            reviewed_by=self.vendor_user,
            reviewed_at=now,
            paid_at=now,
            payout_reference="TEST-PAYOUT-001",
        )

        output = self.run_audit()

        self.assertIn("Withdrawals checked:    1", output)
        self.assertIn("PAID withdrawal has 0 debit entries", output)
        self.assertIn("Total issues found:", output)
        self.assertNotIn("Total issues found:     0", output)
