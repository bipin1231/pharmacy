"""User-management business logic (privilege-escalation rules live here)."""

from django.db import transaction

from apps.core.constants import Role
from apps.core.exceptions import BusinessValidationError

from .models import User


def _check_branch_requirement(role, branch_ids):
    if role != Role.SUPER_ADMIN and not branch_ids:
        raise BusinessValidationError(
            "Branch Admins and Staff must belong to at least one branch.",
            code="branch_required",
        )


@transaction.atomic
def create_user(actor, validated_data):
    data = dict(validated_data)
    password = data.pop("password")
    branches = list(data.pop("branches", []))
    role = data.get("role", Role.STAFF)

    _check_branch_requirement(role, branches)

    user = User(**data)
    user.set_password(password)
    user.save()
    user.branches.set(branches)
    return user


@transaction.atomic
def update_user(actor, user, validated_data):
    data = dict(validated_data)
    password = data.pop("password", None)
    branches = data.pop("branches", None)

    for field, value in data.items():
        setattr(user, field, value)
    if password:
        user.set_password(password)

    if branches is not None:
        if actor.is_super_admin:
            new_branch_ids = {b.pk for b in branches}
        else:
            # A Branch Admin only controls the branches they manage: keep the user's
            # memberships outside that scope untouched and replace the rest.
            managed_ids = set(actor.writable_branches().values_list("pk", flat=True))
            kept = set(user.branches.exclude(pk__in=managed_ids).values_list("pk", flat=True))
            new_branch_ids = kept | {b.pk for b in branches}
    else:
        new_branch_ids = set(user.branches.values_list("pk", flat=True))

    _check_branch_requirement(user.role, new_branch_ids)

    user.save()
    if branches is not None:
        user.branches.set(new_branch_ids)
    return user


@transaction.atomic
def deactivate_user(actor, user):
    if user.pk == actor.pk:
        raise BusinessValidationError("You cannot deactivate your own account.", code="self_deactivation")
    if user.is_active:
        user.is_active = False
        user.save(update_fields=["is_active", "updated_at"])
    return user
