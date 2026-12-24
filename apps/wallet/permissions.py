from rest_framework.permissions import BasePermission


class IsVendor(BasePermission):
    message = "Only vendor accounts can access this resource."

    def has_permission(self, request, view):
        return (
            request.user.is_authenticated
            and request.user.role == "vendor"
        )


class IsStaff(BasePermission):
    message = "Only admin staff members can access this resource."

    def has_permission(self, request, view):
        return (
            request.user.is_authenticated
            and request.user.is_active
            and request.user.is_staff
            and request.user.role == "admin"
        )
