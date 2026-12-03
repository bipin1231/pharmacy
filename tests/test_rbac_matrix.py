"""The permission matrix from the spec, one parametrised row per capability and role.

Detailed behaviour lives in the per-app test modules; this file pins the matrix itself so a
regression in any cell fails with an obvious name.
"""

import pytest

from apps.core.constants import Role

from .conftest import client_for
from .factories import BatchFactory, MedicineFactory, future_date

pytestmark = pytest.mark.django_db

# fixture names (see conftest.py), resolved lazily with request.getfixturevalue
SUPER, BRANCH_ADMIN, STAFF = "super_admin", "admin_a", "staff_a"


@pytest.fixture
def world(branch_a, branch_b, super_admin, admin_a, staff_a):
    med = MedicineFactory()
    own_batch = BatchFactory(branch=branch_a, medicine=med, quantity=50)
    foreign_batch = BatchFactory(branch=branch_b, medicine=med, quantity=50)
    return {"med": med, "own_batch": own_batch, "foreign_batch": foreign_batch}


def user_client(request_fixture, name):
    return client_for(request_fixture.getfixturevalue(name))


# (role fixture, status for: view own branch, view other branch)  -> branches
@pytest.mark.parametrize(
    "who,own,other,write",
    [(SUPER, 200, 200, 201), (BRANCH_ADMIN, 200, 404, 403), (STAFF, 200, 404, 403)],
)
def test_manage_branches(request, world, branch_a, branch_b, who, own, other, write):
    client = user_client(request, who)
    assert client.get(f"/api/v1/branches/{branch_a.pk}/").status_code == own
    assert client.get(f"/api/v1/branches/{branch_b.pk}/").status_code == other
    created = client.post("/api/v1/branches/", {"name": "New", "code": "NEW"}, format="json")
    assert created.status_code == write


@pytest.mark.parametrize("who,expected", [(SUPER, 201), (BRANCH_ADMIN, 201), (STAFF, 403)])
def test_manage_medicines_create(request, world, who, expected):
    payload = {"name": "New med", "category": world["med"].category_id, "sku": "NEW-1", "price": "1.00"}
    assert user_client(request, who).post("/api/v1/medicines/", payload, format="json").status_code == expected


@pytest.mark.parametrize("who,expected", [(SUPER, 204), (BRANCH_ADMIN, 204), (STAFF, 403)])
def test_medicine_soft_delete(request, world, who, expected):
    url = f"/api/v1/medicines/{world['med'].pk}/"
    assert user_client(request, who).delete(url).status_code == expected


@pytest.mark.parametrize("who", [SUPER, BRANCH_ADMIN, STAFF])
def test_everyone_can_read_medicines(request, world, who):
    assert user_client(request, who).get("/api/v1/medicines/").status_code == 200


@pytest.mark.parametrize(
    "who,sees_own,sees_foreign", [(SUPER, True, True), (BRANCH_ADMIN, True, False), (STAFF, True, False)]
)
def test_inventory_view_scope(request, world, who, sees_own, sees_foreign):
    ids = {b["id"] for b in user_client(request, who).get("/api/v1/inventory/batches/").json()["results"]}
    assert (world["own_batch"].pk in ids) is sees_own
    assert (world["foreign_batch"].pk in ids) is sees_foreign


@pytest.mark.parametrize("who,expected_adjust", [(SUPER, 200), (BRANCH_ADMIN, 200), (STAFF, 403)])
def test_inventory_adjust_own_branch(request, world, who, expected_adjust):
    url = f"/api/v1/inventory/batches/{world['own_batch'].pk}/adjust/"
    response = user_client(request, who).post(url, {"quantity_change": -1, "reason": "test"}, format="json")
    assert response.status_code == expected_adjust


@pytest.mark.parametrize("who,expected", [(SUPER, 201), (BRANCH_ADMIN, 201), (STAFF, 403)])
def test_inventory_add_batch_own_branch(request, world, branch_a, who, expected):
    payload = {
        "branch": branch_a.pk, "medicine": world["med"].pk, "batch_number": "NEWLOT",
        "expiry_date": str(future_date(100)), "quantity": 5, "cost_price": "1.00",
    }  # fmt: skip
    assert user_client(request, who).post("/api/v1/inventory/batches/", payload, format="json").status_code == expected


@pytest.mark.parametrize("who,expected", [(SUPER, 200), (BRANCH_ADMIN, 404), (STAFF, 404)])
def test_inventory_other_branch_adjust(request, world, who, expected):
    url = f"/api/v1/inventory/batches/{world['foreign_batch'].pk}/adjust/"
    response = user_client(request, who).post(url, {"quantity_change": -1, "reason": "x"}, format="json")
    assert response.status_code == expected


@pytest.mark.parametrize("who", [SUPER, BRANCH_ADMIN, STAFF])
def test_create_invoice_own_branch(request, world, branch_a, who):
    payload = {"branch": branch_a.pk, "customer_name": "C", "items": [{"medicine": world["med"].pk, "quantity": 1}]}
    assert user_client(request, who).post("/api/v1/invoices/", payload, format="json").status_code == 201


@pytest.mark.parametrize("who,expected", [(SUPER, 201), (BRANCH_ADMIN, 400), (STAFF, 400)])
def test_create_invoice_other_branch(request, world, branch_b, who, expected):
    payload = {"branch": branch_b.pk, "customer_name": "C", "items": [{"medicine": world["med"].pk, "quantity": 1}]}
    assert user_client(request, who).post("/api/v1/invoices/", payload, format="json").status_code == expected


@pytest.mark.parametrize("who,expected", [(SUPER, 200), (BRANCH_ADMIN, 200), (STAFF, 403)])
def test_void_invoice(request, world, branch_a, staff_a_client, who, expected):
    payload = {"branch": branch_a.pk, "customer_name": "C", "items": [{"medicine": world["med"].pk, "quantity": 1}]}
    invoice_id = staff_a_client.post("/api/v1/invoices/", payload, format="json").json()["id"]
    assert user_client(request, who).post(f"/api/v1/invoices/{invoice_id}/void/", {}, format="json").status_code == expected


@pytest.mark.parametrize("who,expected", [(SUPER, 200), (BRANCH_ADMIN, 200), (STAFF, 403)])
def test_manage_users_list(request, world, who, expected):
    assert user_client(request, who).get("/api/v1/users/").status_code == expected


def test_branch_admin_cannot_create_super_admin_or_cross_branch_user(admin_a_client, branch_a, branch_b):
    base = {"username": "x1", "password": "S3cure-pass-123"}
    assert admin_a_client.post("/api/v1/users/", {**base, "role": Role.SUPER_ADMIN}, format="json").status_code == 403
    assert admin_a_client.post("/api/v1/users/", {**base, "branches": [branch_b.pk]}, format="json").status_code == 400
    assert admin_a_client.post("/api/v1/users/", {**base, "branches": [branch_a.pk]}, format="json").status_code == 201


def test_staff_cannot_escalate_through_the_user_api(staff_a_client, staff_a):
    assert staff_a_client.patch(f"/api/v1/users/{staff_a.pk}/", {"role": Role.SUPER_ADMIN}, format="json").status_code == 403
    staff_a.refresh_from_db()
    assert staff_a.role == Role.STAFF
