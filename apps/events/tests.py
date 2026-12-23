import uuid
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.catalog.models import Category, Product
from apps.events.models import Event, Invitation
from apps.events.email_service import deliver_invitation_email
from apps.orders.models import Order
from apps.notifications.models import Notification
from apps.vendors.models import VendorProfile

User = get_user_model()


class EventModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organizer = User.objects.create_user(
            email="organizer@example.com",
            password="testpass123",
        )
        cls.vendor_user = User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            role=User.Role.VENDOR,
        )
        cls.vendor = VendorProfile.objects.create(
            user=cls.vendor_user,
            business_name="Test Fashion",
        )
        cls.category = Category.objects.create(
            name="Test Category",
            slug="test-category",
        )
        cls.product = Product.objects.create(
            vendor=cls.vendor,
            category=cls.category,
            name="Test Product",
            slug="test-product",
            price=Decimal("1200.00"),
        )

    def create_event(self, **kwargs):
        defaults = {
            "organizer": self.organizer,
            "title": "Test Event",
            "description": "Test event description",
            "selected_product": self.product,
            "event_date": date.today() + timedelta(days=30),
            "order_deadline": timezone.now() + timedelta(days=20),
        }
        defaults.update(kwargs)
        return Event.objects.create(**defaults)

    def test_event_creation(self):
        event = self.create_event()

        self.assertEqual(event.organizer, self.organizer)
        self.assertEqual(event.selected_product, self.product)
        self.assertTrue(event.is_active)
        self.assertEqual(event.title, "Test Event")

    def test_event_string_representation(self):
        event = self.create_event()
        self.assertEqual(str(event), "Test Event")

    def test_event_uses_base_model_timestamps(self):
        event = self.create_event()

        self.assertIsNotNone(event.created_at)
        self.assertIsNotNone(event.updated_at)

    def test_organizer_cannot_be_deleted_while_event_exists(self):
        self.create_event()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.organizer.delete()

    def test_selected_product_cannot_be_deleted_while_event_exists(self):
        self.create_event()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.product.delete()


class InvitationModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organizer = User.objects.create_user(
            email="organizer@example.com",
            password="testpass123",
        )
        cls.vendor_user = User.objects.create_user(
            email="vendor@example.com",
            password="testpass123",
            role=User.Role.VENDOR,
        )
        cls.vendor = VendorProfile.objects.create(
            user=cls.vendor_user,
            business_name="Test Fashion",
        )
        cls.category = Category.objects.create(
            name="Test Category",
            slug="test-category",
        )
        cls.product = Product.objects.create(
            vendor=cls.vendor,
            category=cls.category,
            name="Test Product",
            slug="test-product",
            price=Decimal("1200.00"),
        )
        cls.event = Event.objects.create(
            organizer=cls.organizer,
            title="Test Event",
            selected_product=cls.product,
            event_date=date.today() + timedelta(days=30),
            order_deadline=timezone.now() + timedelta(days=20),
        )

    def create_invitation(self, **kwargs):
        defaults = {
            "event": self.event,
            "email": "friend@example.com",
        }
        defaults.update(kwargs)
        return Invitation.objects.create(**defaults)

    def test_invitation_creation(self):
        invitation = self.create_invitation()

        self.assertEqual(invitation.event, self.event)
        self.assertEqual(invitation.status, Invitation.Status.PENDING)
        self.assertIsNone(invitation.invited_user)
        self.assertIsNone(invitation.order)

    def test_invitation_email_is_normalized(self):
        invitation = self.create_invitation(
            email="  FRIEND@Example.COM  ",
        )

        self.assertEqual(invitation.email, "friend@example.com")

    def test_invitation_token_is_generated_and_unique(self):
        first = self.create_invitation()

        second = self.create_invitation(
            email="another@example.com",
        )

        self.assertIsInstance(first.token, uuid.UUID)
        self.assertNotEqual(first.token, second.token)

    def test_invitation_token_must_be_unique(self):
        token = uuid.uuid4()

        self.create_invitation(token=token)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_invitation(
                    email="another@example.com",
                    token=token,
                )

    def test_duplicate_email_in_same_event_is_rejected_case_insensitively(self):
        self.create_invitation(email="friend@example.com")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_invitation(email="FRIEND@EXAMPLE.COM")

    def test_same_email_can_be_invited_to_different_events(self):
        self.create_invitation(email="friend@example.com")

        another_event = Event.objects.create(
            organizer=self.organizer,
            title="Another Event",
            selected_product=self.product,
            event_date=date.today() + timedelta(days=40),
            order_deadline=timezone.now() + timedelta(days=30),
        )

        invitation = Invitation.objects.create(
            event=another_event,
            email="friend@example.com",
        )

        self.assertEqual(invitation.event, another_event)

    def test_invitation_string_representation(self):
        invitation = self.create_invitation()

        self.assertEqual(
            str(invitation),
            "friend@example.com - Test Event",
        )

    def test_invited_user_can_be_associated(self):
        invited_user = User.objects.create_user(
            email="friend@example.com",
            password="testpass123",
        )

        invitation = self.create_invitation(
            invited_user=invited_user,
        )

        self.assertEqual(invitation.invited_user, invited_user)

    def test_invited_user_deletion_sets_null(self):
        invited_user = User.objects.create_user(
            email="friend@example.com",
            password="testpass123",
        )
        invitation = self.create_invitation(
            invited_user=invited_user,
        )

        invited_user.delete()
        invitation.refresh_from_db()

        self.assertIsNone(invitation.invited_user)

    def test_invitation_can_be_linked_to_order(self):
        order = Order.objects.create(
            user=self.organizer,
            delivery_method=Order.DeliveryMethod.DELIVERY,
            subtotal=Decimal("1200.00"),
            total_amount=Decimal("1200.00"),
        )

        invitation = self.create_invitation(order=order)

        self.assertEqual(invitation.order, order)
        self.assertEqual(order.event_invitation, invitation)

    def test_order_deletion_sets_invitation_order_null(self):
        order = Order.objects.create(
            user=self.organizer,
            delivery_method=Order.DeliveryMethod.DELIVERY,
            subtotal=Decimal("1200.00"),
            total_amount=Decimal("1200.00"),
        )
        invitation = self.create_invitation(order=order)

        order.delete()
        invitation.refresh_from_db()

        self.assertIsNone(invitation.order)

    def test_invitation_status_choices(self):
        invitation = self.create_invitation(
            status=Invitation.Status.ACCEPTED,
        )

        self.assertEqual(
            invitation.status,
            Invitation.Status.ACCEPTED,
        )


from rest_framework import status
from rest_framework.test import APITestCase


class InvitationEmailServiceTests(InvitationModelTests):
    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        RONGORA_API_BASE_URL="https://api.example.com",
    )
    def test_successful_delivery_marks_email_as_sent(self):
        invitation = self.create_invitation()

        result = deliver_invitation_email(invitation.pk)

        invitation.refresh_from_db()

        self.assertEqual(result["status"], "sent")
        self.assertEqual(invitation.email_status, Invitation.EmailStatus.SENT)
        self.assertEqual(invitation.email_attempts, 1)
        self.assertIsNotNone(invitation.email_sent_at)
        self.assertIsNone(invitation.email_next_attempt_at)
        self.assertEqual(len(mail.outbox), 1)

    def test_failed_delivery_schedules_retry(self):
        invitation = self.create_invitation()

        with patch(
            "apps.events.email_service.send_mail",
            side_effect=RuntimeError("SMTP unavailable"),
        ):
            result = deliver_invitation_email(invitation.pk)

        invitation.refresh_from_db()

        self.assertEqual(result["status"], "failed")
        self.assertEqual(invitation.email_status, Invitation.EmailStatus.FAILED)
        self.assertEqual(invitation.email_attempts, 1)
        self.assertIn("SMTP unavailable", invitation.email_last_error)
        self.assertIsNotNone(invitation.email_next_attempt_at)
        self.assertGreater(
            invitation.email_next_attempt_at,
            timezone.now(),
        )

    def test_sent_invitation_is_not_sent_twice(self):
        invitation = self.create_invitation(
            email_status=Invitation.EmailStatus.SENT,
            email_attempts=1,
            email_sent_at=timezone.now(),
        )

        with patch("apps.events.email_service.send_mail") as mocked_send:
            result = deliver_invitation_email(invitation.pk)

        self.assertEqual(result["status"], "already_sent")
        mocked_send.assert_not_called()

    def test_sending_invitation_is_not_sent_concurrently(self):
        invitation = self.create_invitation(
            email_status=Invitation.EmailStatus.SENDING,
            email_attempts=1,
        )

        with patch("apps.events.email_service.send_mail") as mocked_send:
            result = deliver_invitation_email(invitation.pk)

        self.assertEqual(result["status"], "already_sending")
        mocked_send.assert_not_called()

    def test_max_attempts_prevents_another_delivery(self):
        invitation = self.create_invitation(
            email_status=Invitation.EmailStatus.FAILED,
            email_attempts=5,
        )

        with patch("apps.events.email_service.send_mail") as mocked_send:
            result = deliver_invitation_email(invitation.pk)

        self.assertEqual(result["status"], "max_attempts_reached")
        mocked_send.assert_not_called()


class EventAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organizer = User.objects.create_user(
            email="api-organizer@example.com",
            password="testpass123",
        )
        cls.other_user = User.objects.create_user(
            email="api-other@example.com",
            password="testpass123",
        )
        cls.vendor_user = User.objects.create_user(
            email="api-vendor@example.com",
            password="testpass123",
            role=User.Role.VENDOR,
        )
        cls.vendor = VendorProfile.objects.create(
            user=cls.vendor_user,
            business_name="API Fashion",
            application_status="approved",
        )
        cls.category = Category.objects.create(
            name="API Category",
            slug="api-category",
        )
        cls.product = Product.objects.create(
            vendor=cls.vendor,
            category=cls.category,
            name="API Product",
            slug="api-product",
            price=Decimal("1500.00"),
            is_active=True,
        )

    def setUp(self):
        self.client.force_authenticate(user=self.organizer)
        self.list_url = "/api/events/"

    def valid_payload(self, **overrides):
        payload = {
            "title": "API Test Event",
            "description": "Event created through API",
            "selected_product": self.product.pk,
            "event_date": (
                timezone.localdate() + timedelta(days=30)
            ).isoformat(),
            "order_deadline": (
                timezone.now() + timedelta(days=20)
            ).isoformat(),
            "is_active": True,
        }
        payload.update(overrides)
        return payload

    def create_event(self, organizer=None):
        return Event.objects.create(
            organizer=organizer or self.organizer,
            title="Existing Event",
            description="Existing description",
            selected_product=self.product,
            event_date=timezone.localdate() + timedelta(days=30),
            order_deadline=timezone.now() + timedelta(days=20),
        )

    def test_authenticated_user_can_create_event(self):
        response = self.client.post(
            self.list_url,
            self.valid_payload(),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Event.objects.count(), 1)

        event = Event.objects.get()
        self.assertEqual(event.organizer, self.organizer)
        self.assertEqual(event.selected_product, self.product)

    def test_unauthenticated_user_cannot_create_event(self):
        self.client.force_authenticate(user=None)

        response = self.client.post(
            self.list_url,
            self.valid_payload(),
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(Event.objects.count(), 0)

    def test_user_can_only_list_own_events(self):
        own_event = self.create_event()
        self.create_event(organizer=self.other_user)

        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], own_event.pk)

    def test_organizer_can_retrieve_own_event(self):
        event = self.create_event()

        response = self.client.get(
            f"{self.list_url}{event.pk}/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], event.pk)

    def test_user_cannot_retrieve_another_users_event(self):
        event = self.create_event(organizer=self.other_user)

        response = self.client.get(
            f"{self.list_url}{event.pk}/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_organizer_can_update_own_event(self):
        event = self.create_event()

        response = self.client.patch(
            f"{self.list_url}{event.pk}/",
            {"title": "Updated Event"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        event.refresh_from_db()
        self.assertEqual(event.title, "Updated Event")

    def test_user_cannot_update_another_users_event(self):
        event = self.create_event(organizer=self.other_user)

        response = self.client.patch(
            f"{self.list_url}{event.pk}/",
            {"title": "Unauthorized Update"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        event.refresh_from_db()
        self.assertEqual(event.title, "Existing Event")

    def test_organizer_can_delete_own_event(self):
        event = self.create_event()

        response = self.client.delete(
            f"{self.list_url}{event.pk}/"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )
        self.assertFalse(Event.objects.filter(pk=event.pk).exists())

    def test_inactive_product_is_rejected(self):
        inactive_product = Product.objects.create(
            vendor=self.vendor,
            category=self.category,
            name="Inactive API Product",
            slug="inactive-api-product",
            price=Decimal("1000.00"),
            is_active=False,
        )

        response = self.client.post(
            self.list_url,
            self.valid_payload(
                selected_product=inactive_product.pk,
            ),
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(Event.objects.count(), 0)

    def test_past_event_date_is_rejected(self):
        response = self.client.post(
            self.list_url,
            self.valid_payload(
                event_date=(
                    timezone.localdate() - timedelta(days=1)
                ).isoformat(),
            ),
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(Event.objects.count(), 0)


    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        RONGORA_API_BASE_URL="https://api.example.com",
        CELERY_TASK_ALWAYS_EAGER=True,
        CELERY_TASK_EAGER_PROPAGATES=True,
    )
    def test_invitation_sends_email_to_unregistered_user(self):
        event = self.create_event()

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"{self.list_url}{event.pk}/invitations/",
                {"email": "new-friend@example.com"},
                format="json",
            )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            mail.outbox[0].to,
            ["new-friend@example.com"],
        )
        self.assertIn(event.title, mail.outbox[0].subject)
        self.assertIn("/accept/", mail.outbox[0].body)
        self.assertIn("/decline/", mail.outbox[0].body)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        RONGORA_API_BASE_URL="https://api.example.com",
        CELERY_TASK_ALWAYS_EAGER=True,
        CELERY_TASK_EAGER_PROPAGATES=True,
    )
    def test_registered_invitee_receives_email_and_notification(self):
        invited_user = User.objects.create_user(
            email="registered-friend@example.com",
            password="testpass123",
        )
        event = self.create_event()

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"{self.list_url}{event.pk}/invitations/",
                {"email": invited_user.email},
                format="json",
            )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            mail.outbox[0].to,
            [invited_user.email],
        )
        self.assertTrue(
            Notification.objects.filter(
                user=invited_user,
                title="Event invitation",
            ).exists()
        )
