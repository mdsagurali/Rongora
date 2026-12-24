from io import BytesIO

from PIL import Image
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import User
from .models import DriverProfile


class DeliveryAPITests(APITestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            email="customer-api@example.com",
            password="TestPass123!",
            role=User.Role.CUSTOMER,
        )
        self.admin = User.objects.create_user(
            email="admin-api@example.com",
            password="TestPass123!",
            role=User.Role.ADMIN,
            is_staff=True,
        )
        self.vendor = User.objects.create_user(
            email="vendor-api@example.com",
            password="TestPass123!",
            role=User.Role.VENDOR,
        )
        self.manager = User.objects.create_user(
            email="manager-api@example.com",
            password="TestPass123!",
            role=User.Role.MANAGER,
            is_staff=True,
        )

    def tearDown(self):
        for profile in DriverProfile.objects.all():
            for field_name in (
                "profile_photo",
                "nid_front",
                "nid_back",
                "driving_license",
                "vehicle_document",
            ):
                file_field = getattr(profile, field_name)
                if file_field and file_field.name:
                    file_field.storage.delete(file_field.name)
        super().tearDown()

    def make_image(self, filename):
        image = Image.new("RGB", (10, 10), color="white")
        buffer = BytesIO()
        image.save(buffer, format="JPEG")
        return SimpleUploadedFile(
            filename,
            buffer.getvalue(),
            content_type="image/jpeg",
        )

    def application_payload(self):
        return {
            "profile_photo": self.make_image("photo.jpg"),
            "nid_front": self.make_image("nid-front.jpg"),
            "nid_back": self.make_image("nid-back.jpg"),
            "driving_license": self.make_image("license.jpg"),
            "vehicle_document": self.make_image("vehicle.jpg"),
            "vehicle_type": "Motorcycle",
            "vehicle_registration_number": "DHAKA-API-12345",
        }

    def create_application(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.post(
            reverse("driver-application-create"),
            self.application_payload(),
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        return DriverProfile.objects.get(pk=response.data["id"])

    def approve_and_verify(self, profile):
        self.client.force_authenticate(user=self.admin)

        response = self.client.post(
            reverse(
                "admin-driver-application-review",
                kwargs={"pk": profile.pk},
            ),
            {"approve": True},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.post(
            reverse(
                "admin-driver-kyc-review",
                kwargs={"pk": profile.pk},
            ),
            {"verify": True},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        profile.refresh_from_db()
        self.customer.refresh_from_db()
        return profile

    def test_customer_can_submit_application(self):
        profile = self.create_application()

        self.assertEqual(
            profile.application_status,
            DriverProfile.ApplicationStatus.PENDING,
        )
        self.assertEqual(profile.user, self.customer)

    def test_unauthenticated_user_cannot_apply(self):
        response = self.client.post(
            reverse("driver-application-create"),
            {},
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_vendor_cannot_apply(self):
        self.client.force_authenticate(user=self.vendor)
        response = self.client.post(
            reverse("driver-application-create"),
            self.application_payload(),
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_driver_can_view_own_profile(self):
        profile = self.create_application()
        self.approve_and_verify(profile)

        self.client.force_authenticate(user=self.customer)
        response = self.client.get(reverse("driver-me"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], profile.pk)

    def test_verified_driver_can_update_availability(self):
        profile = self.create_application()
        self.approve_and_verify(profile)

        self.client.force_authenticate(user=self.customer)
        response = self.client.patch(
            reverse("driver-availability"),
            {"is_online": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        profile.refresh_from_db()
        self.assertTrue(profile.is_online)

    def test_admin_can_list_driver_applications(self):
        self.create_application()
        self.client.force_authenticate(user=self.admin)

        response = self.client.get(
            reverse("admin-driver-applications")
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

    def test_manager_cannot_access_admin_application_list(self):
        self.client.force_authenticate(user=self.manager)

        response = self.client.get(
            reverse("admin-driver-applications")
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_review_application(self):
        profile = self.create_application()
        self.client.force_authenticate(user=self.admin)

        response = self.client.post(
            reverse(
                "admin-driver-application-review",
                kwargs={"pk": profile.pk},
            ),
            {"approve": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.role, User.Role.DRIVER)

    def test_admin_can_review_kyc(self):
        profile = self.create_application()
        self.client.force_authenticate(user=self.admin)

        self.client.post(
            reverse(
                "admin-driver-application-review",
                kwargs={"pk": profile.pk},
            ),
            {"approve": True},
            format="json",
        )

        response = self.client.post(
            reverse(
                "admin-driver-kyc-review",
                kwargs={"pk": profile.pk},
            ),
            {"verify": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        profile.refresh_from_db()
        self.assertEqual(
            profile.kyc_status,
            DriverProfile.KYCStatus.VERIFIED,
        )

    def test_driver_can_download_own_private_document(self):
        profile = self.create_application()
        self.approve_and_verify(profile)

        self.client.force_authenticate(user=self.customer)
        response = self.client.get(
            reverse(
                "driver-document-download",
                kwargs={"document_type": "nid_front"},
            )
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response["X-Content-Type-Options"],
            "nosniff",
        )
        self.assertEqual(
            response["Cache-Control"],
            "private, no-store",
        )

    def test_admin_can_download_driver_document(self):
        profile = self.create_application()
        self.client.force_authenticate(user=self.admin)

        response = self.client.get(
            reverse(
                "driver-document-download",
                kwargs={"document_type": "nid_front"},
            ),
            {"profile_id": profile.pk},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_manager_cannot_download_driver_document(self):
        profile = self.create_application()
        self.client.force_authenticate(user=self.manager)

        response = self.client.get(
            reverse(
                "driver-document-download",
                kwargs={"document_type": "nid_front"},
            ),
            {"profile_id": profile.pk},
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_driver_cannot_download_another_drivers_document_by_profile_id(self):
        from django.core.files.base import ContentFile

        own_profile = self.create_application()
        self.approve_and_verify(own_profile)

        other_user = User.objects.create_user(
            email="other-driver-document@example.com",
            password="TestPass123!",
            role=User.Role.DRIVER,
        )

        other_profile = DriverProfile.objects.create(
            user=other_user,
            profile_photo="",
            nid_front="",
            nid_back="",
            driving_license="",
            vehicle_document="",
            vehicle_type="Motorcycle",
            vehicle_registration_number="OTHER-DRIVER-TEST-001",
            application_status=DriverProfile.ApplicationStatus.APPROVED,
            kyc_status=DriverProfile.KYCStatus.VERIFIED,
        )

        other_profile.nid_front.save(
            "other-driver-nid.jpg",
            ContentFile(b"OTHER-DRIVER-SECRET"),
            save=True,
        )

        own_profile.nid_front.open("rb")
        own_content = own_profile.nid_front.read()
        own_profile.nid_front.close()

        self.client.force_authenticate(user=self.customer)
        response = self.client.get(
            reverse(
                "driver-document-download",
                kwargs={"document_type": "nid_front"},
            ),
            {"profile_id": other_profile.pk},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        downloaded_content = b"".join(response.streaming_content)

        self.assertEqual(downloaded_content, own_content)
        self.assertNotEqual(
            downloaded_content,
            b"OTHER-DRIVER-SECRET",
        )

    def test_unknown_document_type_returns_404(self):
        profile = self.create_application()
        self.client.force_authenticate(user=self.admin)

        response = self.client.get(
            reverse(
                "driver-document-download",
                kwargs={"document_type": "unknown"},
            ),
            {"profile_id": profile.pk},
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
