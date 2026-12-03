import pytest

from apps.accounts.models import User
from apps.core.constants import Role

from .factories import DEFAULT_PASSWORD, UserFactory
from .helpers import error_code

URL = "/api/v1/users/"

pytestmark = pytest.mark.django_db


def _payload(**overrides):
    data = {"username": "newuser", "password": DEFAULT_PASSWORD, "role": Role.STAFF}
    data.update(overrides)
    return data


def _usernames(response):
    return {row["username"] for row in response.json()["results"]}


# ------------------------------------------------------------------ Super Admin
def test_super_admin_creates_branch_admin(super_client, branch_a):
    response = super_client.post(
        URL, _payload(role=Role.BRANCH_ADMIN, branches=[branch_a.pk]), format="json"
    )
    assert response.status_code == 201
    body = response.json()
    assert body["role"] == Role.BRANCH_ADMIN and body["branches"] == [branch_a.pk]
    assert "password" not in body
    assert User.objects.get(username="newuser").check_password(DEFAULT_PASSWORD)


def test_super_admin_can_create_another_super_admin_without_branches(super_client):
    response = super_client.post(URL, _payload(role=Role.SUPER_ADMIN), format="json")
    assert response.status_code == 201


def test_non_super_user_requires_a_branch(super_client):
    response = super_client.post(URL, _payload(role=Role.STAFF), format="json")
    assert response.status_code == 400
    assert error_code(response) == "branch_required"


def test_weak_password_rejected(super_client, branch_a):
    response = super_client.post(
        URL, _payload(password="123", branches=[branch_a.pk]), format="json"
    )
    assert response.status_code == 400


def test_super_admin_lists_everyone_and_filters_by_role(super_client, admin_a, staff_a, staff_b):
    assert {"admin_a", "staff_a", "staff_b", "super"} <= _usernames(super_client.get(URL))
    only_staff = _usernames(super_client.get(URL, {"role": Role.STAFF}))
    assert only_staff == {"staff_a", "staff_b"}


def test_delete_deactivates_instead_of_removing(super_client, staff_a):
    assert super_client.delete(f"{URL}{staff_a.pk}/").status_code == 204
    staff_a.refresh_from_db()
    assert staff_a.is_active is False


def test_cannot_deactivate_self(super_client, super_admin):
    response = super_client.delete(f"{URL}{super_admin.pk}/")
    assert response.status_code == 400
    response = super_client.patch(f"{URL}{super_admin.pk}/", {"is_active": False}, format="json")
    assert response.status_code == 400


# ------------------------------------------------------------------ Branch Admin
def test_branch_admin_creates_staff_in_own_branch(admin_a_client, branch_a):
    response = admin_a_client.post(URL, _payload(branches=[branch_a.pk]), format="json")
    assert response.status_code == 201
    assert response.json()["role"] == Role.STAFF


def test_branch_admin_role_defaults_to_staff(admin_a_client, branch_a):
    data = {"username": "nr", "password": DEFAULT_PASSWORD, "branches": [branch_a.pk]}
    response = admin_a_client.post(URL, data, format="json")
    assert response.status_code == 201
    assert response.json()["role"] == Role.STAFF


@pytest.mark.parametrize("role", [Role.SUPER_ADMIN, Role.BRANCH_ADMIN])
def test_branch_admin_cannot_create_privileged_users(admin_a_client, branch_a, role):
    response = admin_a_client.post(URL, _payload(role=role, branches=[branch_a.pk]), format="json")
    assert response.status_code == 403
    assert not User.objects.filter(username="newuser").exists()


def test_branch_admin_cannot_assign_unmanaged_branch(admin_a_client, branch_a, branch_b):
    response = admin_a_client.post(URL, _payload(branches=[branch_b.pk]), format="json")
    assert response.status_code == 400
    response = admin_a_client.post(URL, _payload(branches=[branch_a.pk, branch_b.pk]), format="json")
    assert response.status_code == 400
    assert not User.objects.filter(username="newuser").exists()


def test_branch_admin_lists_only_staff_in_own_branches(admin_a_client, admin_a, staff_a, staff_b, admin_b):
    assert _usernames(admin_a_client.get(URL)) == {"staff_a"}


def test_branch_admin_cannot_see_staff_from_other_branch(admin_a_client, staff_b):
    assert admin_a_client.get(f"{URL}{staff_b.pk}/").status_code == 404
    assert admin_a_client.patch(f"{URL}{staff_b.pk}/", {"first_name": "x"}, format="json").status_code == 404
    assert admin_a_client.delete(f"{URL}{staff_b.pk}/").status_code == 404


def test_branch_admin_cannot_touch_admins(admin_a_client, branch_a):
    peer = UserFactory(role=Role.BRANCH_ADMIN, branches=[branch_a])
    assert admin_a_client.get(f"{URL}{peer.pk}/").status_code == 404
    assert admin_a_client.patch(f"{URL}{peer.pk}/", {"first_name": "x"}, format="json").status_code == 404


def test_branch_admin_updates_staff(admin_a_client, staff_a):
    response = admin_a_client.patch(f"{URL}{staff_a.pk}/", {"first_name": "Sam"}, format="json")
    assert response.status_code == 200
    assert response.json()["first_name"] == "Sam"


def test_branch_admin_cannot_promote_staff(admin_a_client, staff_a):
    response = admin_a_client.patch(f"{URL}{staff_a.pk}/", {"role": Role.SUPER_ADMIN}, format="json")
    assert response.status_code == 403
    staff_a.refresh_from_db()
    assert staff_a.role == Role.STAFF


def test_branch_admin_edit_preserves_memberships_outside_their_scope(
    admin_a_client, staff_a, branch_a, branch_b
):
    staff_a.branches.add(branch_b)  # staff works in A (admin's) and B (not admin's)
    response = admin_a_client.patch(f"{URL}{staff_a.pk}/", {"branches": [branch_a.pk]}, format="json")
    assert response.status_code == 200
    assert set(staff_a.branches.values_list("pk", flat=True)) == {branch_a.pk, branch_b.pk}


def test_removing_last_branch_is_rejected(super_client, staff_a):
    response = super_client.patch(f"{URL}{staff_a.pk}/", {"branches": []}, format="json")
    assert response.status_code == 400
    assert error_code(response) == "branch_required"


def test_password_can_be_changed_on_update(super_client, staff_a):
    response = super_client.patch(f"{URL}{staff_a.pk}/", {"password": "An0ther-pass-456"}, format="json")
    assert response.status_code == 200
    staff_a.refresh_from_db()
    assert staff_a.check_password("An0ther-pass-456")


# ------------------------------------------------------------------ Staff
def test_staff_has_no_access_to_user_management(staff_a_client, staff_a):
    assert staff_a_client.get(URL).status_code == 403
    assert staff_a_client.post(URL, _payload(), format="json").status_code == 403
    assert staff_a_client.get(f"{URL}{staff_a.pk}/").status_code == 403


def test_unauthenticated_is_401(api_client):
    assert api_client.get(URL).status_code == 401
