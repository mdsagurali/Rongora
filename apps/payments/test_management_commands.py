from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase


class ReleaseExpiredReservationsCommandTests(SimpleTestCase):
    @patch(
        "apps.payments.management.commands.release_expired_reservations."
        "release_expired_reservations"
    )
    def test_command_runs_cleanup_and_reports_count(self, cleanup):
        cleanup.return_value = 3
        output = StringIO()

        call_command(
            "release_expired_reservations",
            stdout=output,
        )

        cleanup.assert_called_once_with()
        self.assertIn("3", output.getvalue())

    @patch(
        "apps.payments.management.commands.release_expired_reservations."
        "release_expired_reservations"
    )
    def test_dry_run_counts_without_releasing(self, cleanup):
        cleanup.return_value = 5
        output = StringIO()

        call_command(
            "release_expired_reservations",
            "--dry-run",
            stdout=output,
        )

        cleanup.assert_called_once_with(dry_run=True)
        self.assertIn("5", output.getvalue())
        self.assertIn("none were released", output.getvalue())
