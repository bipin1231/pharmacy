import pytest

from .helpers import error_code

URL = "/api/v1/branches/"

pytestmark = pytest.mark.django_db


def _ids(response):
    return {row["id"] for row in response.json()["results"]}


def test_super_admin_lists_all_branches(super_client, branch_a, branch_b):
    assert _ids(super_client.get(URL)) == {branch_a.pk, branch_b.pk}


def test_super_admin_crud(super_client):
    created = super_client.post(
        URL, {"name": "North", "code": "nth", "address": "x", "phone": "1"}, format="json"
    )
    assert created.status_code == 201
    assert created.json()["code"] == "NTH"  # normalised to upper case
    pk = created.json()["id"]

    patched = super_client.patch(f"{URL}{pk}/", {"phone": "999"}, format="json")
    assert patched.status_code == 200 and patched.json()["phone"] == "999"

    assert super_client.delete(f"{URL}{pk}/").status_code == 204
    assert super_client.get(f"{URL}{pk}/").status_code == 404


def test_duplicate_code_and_name_rejected(super_client, branch_a):
    dup_code = super_client.post(URL, {"name": "Other", "code": "bra"}, format="json")
    assert dup_code.status_code == 400
    dup_name = super_client.post(URL, {"name": "Branch A", "code": "ZZZ"}, format="json")
    assert dup_name.status_code == 400


def test_branch_admin_and_staff_only_see_own_branch(admin_a_client, staff_a_client, branch_a, branch_b):
    assert _ids(admin_a_client.get(URL)) == {branch_a.pk}
    assert _ids(staff_a_client.get(URL)) == {branch_a.pk}


def test_other_branch_detail_is_404_not_403(admin_a_client, staff_a_client, branch_b):
    for client in (admin_a_client, staff_a_client):
        response = client.get(f"{URL}{branch_b.pk}/")
        assert response.status_code == 404
        assert error_code(response) == "not_found"


def test_branch_admin_and_staff_cannot_write(admin_a_client, staff_a_client, branch_a):
    for client in (admin_a_client, staff_a_client):
        assert client.post(URL, {"name": "X", "code": "X"}, format="json").status_code == 403
        assert client.patch(f"{URL}{branch_a.pk}/", {"phone": "1"}, format="json").status_code == 403
        assert client.delete(f"{URL}{branch_a.pk}/").status_code == 403


def test_unauthenticated_is_401(api_client):
    assert api_client.get(URL).status_code == 401


def test_deactivated_branch_hidden_from_non_super_users(admin_a_client, super_client, branch_a):
    branch_a.is_active = False
    branch_a.save()
    # the admin's own (now inactive) branch drops out of their scope entirely
    assert _ids(admin_a_client.get(URL)) == set()
    # Super Admin can still see and reactivate it
    assert branch_a.pk in _ids(super_client.get(URL))


def test_search_and_filter(super_client, branch_a, branch_b):
    assert _ids(super_client.get(URL, {"search": "BRB"})) == {branch_b.pk}
    branch_b.is_active = False
    branch_b.save()
    assert _ids(super_client.get(URL, {"is_active": "false"})) == {branch_b.pk}
