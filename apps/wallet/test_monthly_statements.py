from datetime import date
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.vendors.models import VendorProfile
from apps.wallet.services import (
    generate_vendor_statements_for_period,
    get_previous_statement_period,
)


User = get_user_model()


class MonthlyStatementOrchestrationTests(TestCase):
    def create_vendor(
        self,
        email,
        *,
        application_status=VendorProfile.ApplicationStatus.APPROVED,
        kyc_status=VendorProfile.KYCStatus.VERIFIED,
    ):
        user = User.objects.create_user(
            email=email,
            password="TestPassword123!",
            role="vendor",
        )
        return VendorProfile.objects.create(
            user=user,
            business_name=email,
            application_status=application_status,
            kyc_status=kyc_status,
        )

    def test_previous_month_period(self):
        start, end = get_previous_statement_period(
            date(2026, 12, 23)
        )

        self.assertEqual(start, date(2026, 11, 1))
        self.assertEqual(end, date(2026, 11, 30))

    def test_previous_month_period_handles_january(self):
        start, end = get_previous_statement_period(
            date(2027, 1, 10)
        )

        self.assertEqual(start, date(2026, 12, 1))
        self.assertEqual(end, date(2026, 12, 31))

    @patch("apps.wallet.services.generate_vendor_statement")
    def test_only_approved_verified_vendors_are_processed(
        self,
        generate_mock,
    ):
        eligible = self.create_vendor("eligible@example.com")
        self.create_vendor(
            "pending@example.com",
            application_status=VendorProfile.ApplicationStatus.PENDING,
        )
        self.create_vendor(
            "unverified@example.com",
            kyc_status=VendorProfile.KYCStatus.PENDING,
        )

        generate_mock.return_value = {"created": True}

        result = generate_vendor_statements_for_period(
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 30),
        )

        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["created"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(generate_mock.call_count, 1)
        self.assertEqual(
            generate_mock.call_args.kwargs["vendor"].pk,
            eligible.pk,
        )

    @patch("apps.wallet.services.generate_vendor_statement")
    def test_one_vendor_failure_does_not_stop_other_vendors(
        self,
        generate_mock,
    ):
        first = self.create_vendor("first@example.com")
        second = self.create_vendor("second@example.com")

        def generate(*, vendor, **kwargs):
            if vendor.pk == first.pk:
                raise RuntimeError("Simulated vendor failure")
            return {"created": True}

        generate_mock.side_effect = generate

        result = generate_vendor_statements_for_period(
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 30),
        )

        self.assertEqual(result["eligible"], 2)
        self.assertEqual(result["created"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(
            result["errors"][0]["vendor_id"],
            first.pk,
        )

    @patch("apps.wallet.services.generate_vendor_statement")
    def test_dry_run_does_not_generate_statements(self, generate_mock):
        self.create_vendor("dryrun@example.com")

        result = generate_vendor_statements_for_period(
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 30),
            dry_run=True,
        )

        self.assertTrue(result["dry_run"])
        self.assertEqual(result["eligible"], 1)
        generate_mock.assert_not_called()

    def test_management_command_dry_run_with_explicit_month(self):
        self.create_vendor("command@example.com")
        output = StringIO()

        call_command(
            "generate_vendor_statements",
            month="2026-11",
            dry_run=True,
            stdout=output,
        )

        self.assertIn("2026-11-01 to 2026-11-30", output.getvalue())
        self.assertIn("Eligible vendors: 1", output.getvalue())
        self.assertIn("DRY RUN", output.getvalue())
