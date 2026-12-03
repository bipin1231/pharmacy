"""Reusable DRF permission classes.

Permissions answer "may this *role* attempt this kind of action at all?" (-> 403).
Which *objects* a user can see is decided by queryset scoping (-> 404); see mixins.py.
"""

from rest_framework.permissions import SAFE_METHODS, BasePermission

from .constants import Role


def _role(request):
    user = request.user
    return getattr(user, "role", None) if user and user.is_authenticated else None


class IsSuperAdmin(BasePermission):
    message = "Only a Super Admin can perform this action."

    def has_permission(self, request, view):
        return _role(request) == Role.SUPER_ADMIN


class IsSuperOrBranchAdmin(BasePermission):
    message = "Only an admin can perform this action."

    def has_permission(self, request, view):
        return _role(request) in (Role.SUPER_ADMIN, Role.BRANCH_ADMIN)


class SuperAdminWriteElseRead(BasePermission):
    """Any authenticated user may read; only Super Admin may write (branches)."""

    message = "Only a Super Admin can modify this resource."

    def has_permission(self, request, view):
        role = _role(request)
        if role is None:
            return False
        if request.method in SAFE_METHODS:
            return True
        return role == Role.SUPER_ADMIN


class AdminWriteElseRead(BasePermission):
    """Any authenticated user may read; Super/Branch Admin may write (medicines, stock)."""

    message = "Staff accounts have read-only access to this resource."

    def has_permission(self, request, view):
        role = _role(request)
        if role is None:
            return False
        if request.method in SAFE_METHODS:
            return True
        if role in (Role.SUPER_ADMIN, Role.BRANCH_ADMIN):
            return True
        # Let branch scoping return 404 for foreign batches before denying staff.
        return role == Role.STAFF and getattr(view, "action", None) == "adjust"

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS:
            return True
        return _role(request) in (Role.SUPER_ADMIN, Role.BRANCH_ADMIN)
