import pytest
from rest_framework.test import APIClient

from apps.core.constants import Role

from .factories import BranchFactory, UserFactory


@pytest.fixture
def api_client():
    return APIClient()


def client_for(user):
    """APIClient authenticated as ``user`` (bypasses token issuance for speed)."""
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def make_client():
    return client_for


# --- two branches -----------------------------------------------------------------
@pytest.fixture
def branch_a(db):
    return BranchFactory(name="Branch A", code="BRA")


@pytest.fixture
def branch_b(db):
    return BranchFactory(name="Branch B", code="BRB")


# --- one user per role (+ a second branch admin / staff in the other branch) --------
@pytest.fixture
def super_admin(db):
    return UserFactory(username="super", role=Role.SUPER_ADMIN)


@pytest.fixture
def admin_a(branch_a):
    return UserFactory(username="admin_a", role=Role.BRANCH_ADMIN, branches=[branch_a])


@pytest.fixture
def admin_b(branch_b):
    return UserFactory(username="admin_b", role=Role.BRANCH_ADMIN, branches=[branch_b])


@pytest.fixture
def staff_a(branch_a):
    return UserFactory(username="staff_a", role=Role.STAFF, branches=[branch_a])


@pytest.fixture
def staff_b(branch_b):
    return UserFactory(username="staff_b", role=Role.STAFF, branches=[branch_b])


# --- authenticated clients ---------------------------------------------------------
@pytest.fixture
def super_client(super_admin):
    return client_for(super_admin)


@pytest.fixture
def admin_a_client(admin_a):
    return client_for(admin_a)


@pytest.fixture
def admin_b_client(admin_b):
    return client_for(admin_b)


@pytest.fixture
def staff_a_client(staff_a):
    return client_for(staff_a)


@pytest.fixture
def staff_b_client(staff_b):
    return client_for(staff_b)
