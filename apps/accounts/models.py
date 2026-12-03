from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.db import models

from apps.branches.models import Branch
from apps.core.constants import Role
from apps.core.models import TimeStampedModel

__all__ = ["Role", "User", "UserManager"]


class UserManager(DjangoUserManager):
    # Keep the manager out of migrations so the hand-written/auto-generated migration
    # state stays identical.
    use_in_migrations = False

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", Role.SUPER_ADMIN)
        return super().create_superuser(username, email, password, **extra_fields)


class User(TimeStampedModel, AbstractUser):
    """Custom user. ``is_active`` is used for deactivation (never hard-delete users)."""

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STAFF)
    branches = models.ManyToManyField(Branch, related_name="users", blank=True)

    objects = UserManager()

    class Meta:
        ordering = ["username"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(role__in=Role.values), name="user_role_valid"
            ),
        ]

    def __str__(self):
        return f"{self.username} ({self.role})"

    # -- role helpers -------------------------------------------------------------
    @property
    def is_super_admin(self):
        return self.role == Role.SUPER_ADMIN

    @property
    def is_branch_admin(self):
        return self.role == Role.BRANCH_ADMIN

    @property
    def is_pharmacy_staff(self):
        return self.role == Role.STAFF

    # -- branch scoping -----------------------------------------------------------
    def readable_branches(self):
        """Branches whose data this user may read. Super Admin: every branch."""
        if self.is_super_admin:
            return Branch.objects.all()
        return self.branches.filter(is_active=True)

    def writable_branches(self):
        """Branches this user may transact in. Deactivated branches are excluded for everyone."""
        if self.is_super_admin:
            return Branch.objects.filter(is_active=True)
        return self.branches.filter(is_active=True)

    @property
    def is_operational(self):
        """Active account that (unless Super Admin) belongs to >= 1 active branch."""
        if not self.is_active:
            return False
        if self.is_super_admin:
            return True
        return self.branches.filter(is_active=True).exists()
