from unittest.mock import patch

from django.test import SimpleTestCase

from apps.payments.tasks import release_expired_stock_reservations_task


class ExpiredReservationTaskTests(SimpleTestCase):
    @patch("apps.payments.tasks.release_expired_reservations")
    def test_task_calls_cleanup_and_returns_release_count(self, cleanup):
        cleanup.return_value = 3

        result = release_expired_stock_reservations_task()

        cleanup.assert_called_once_with()
        self.assertEqual(result, {"released_count": 3})
