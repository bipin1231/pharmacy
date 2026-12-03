import pytest

from apps.core.constants import Role

from .factories import DEFAULT_PASSWORD, BranchFactory, UserFactory
from .helpers import error_code

LOGIN = "/api/v1/auth/login/"
REFRESH = "/api/v1/auth/refresh/"
LOGOUT = "/api/v1/auth/logout/"
ME = "/api/v1/auth/me/"

pytestmark = pytest.mark.django_db


def _login(client, username, password=DEFAULT_PASSWORD):
    return client.post(LOGIN, {"username": username, "password": password}, format="json")


def test_login_success_returns_tokens_and_profile(api_client, staff_a):
    response = _login(api_client, "staff_a")
    assert response.status_code == 200
    body = response.json()
    assert body["access"] and body["refresh"]
    assert body["user"]["role"] == Role.STAFF
    assert body["user"]["username"] == "staff_a"


def test_login_wrong_password_is_401_with_envelope(api_client, staff_a):
    response = _login(api_client, "staff_a", "wrong-password")
    assert response.status_code == 401
    assert error_code(response) == "not_authenticated"


def test_login_unknown_user_is_401(api_client):
    assert _login(api_client, "nobody").status_code == 401


def test_inactive_user_cannot_login(api_client, staff_a):
    staff_a.is_active = False
    staff_a.save()
    assert _login(api_client, "staff_a").status_code == 401


def test_user_whose_only_branch_is_deactivated_cannot_login(api_client, branch_a, staff_a):
    branch_a.is_active = False
    branch_a.save()
    assert _login(api_client, "staff_a").status_code == 401


def test_super_admin_can_login_without_branches(api_client, super_admin):
    assert _login(api_client, "super").status_code == 200


def test_unauthenticated_request_is_401(api_client):
    response = api_client.get(ME)
    assert response.status_code == 401
    assert error_code(response) == "not_authenticated"


def test_me_returns_profile_with_branches(api_client, staff_a):
    token = _login(api_client, "staff_a").json()["access"]
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    response = api_client.get(ME)
    assert response.status_code == 200
    assert response.json()["branches"][0]["code"] == "BRA"


def test_refresh_returns_new_access_and_rotates(api_client, staff_a):
    refresh = _login(api_client, "staff_a").json()["refresh"]
    response = api_client.post(REFRESH, {"refresh": refresh}, format="json")
    assert response.status_code == 200
    assert response.json()["access"]
    # rotation blacklists the old refresh token
    reuse = api_client.post(REFRESH, {"refresh": refresh}, format="json")
    assert reuse.status_code == 401


def test_refresh_rejected_for_user_deactivated_after_login(api_client, staff_a):
    refresh = _login(api_client, "staff_a").json()["refresh"]
    staff_a.is_active = False
    staff_a.save()
    response = api_client.post(REFRESH, {"refresh": refresh}, format="json")
    assert response.status_code == 401


def test_logout_blacklists_refresh_token(api_client, staff_a):
    tokens = _login(api_client, "staff_a").json()
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    response = api_client.post(LOGOUT, {"refresh": tokens["refresh"]}, format="json")
    assert response.status_code == 204
    api_client.credentials()
    reuse = api_client.post(REFRESH, {"refresh": tokens["refresh"]}, format="json")
    assert reuse.status_code == 401


def test_logout_requires_authentication(api_client, staff_a):
    refresh = _login(api_client, "staff_a").json()["refresh"]
    response = api_client.post(LOGOUT, {"refresh": refresh}, format="json")
    assert response.status_code == 401


def test_logout_rejects_another_users_refresh_token(api_client, staff_a, admin_a):
    other_refresh = _login(api_client, "admin_a").json()["refresh"]
    access = _login(api_client, "staff_a").json()["access"]
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    response = api_client.post(LOGOUT, {"refresh": other_refresh}, format="json")
    assert response.status_code == 401


def test_logout_with_garbage_token_is_400(api_client, staff_a):
    access = _login(api_client, "staff_a").json()["access"]
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    response = api_client.post(LOGOUT, {"refresh": "not-a-token"}, format="json")
    assert response.status_code == 400
    assert error_code(response) == "validation_error"


def test_existing_access_token_stops_working_when_user_deactivated(api_client, staff_a):
    token = _login(api_client, "staff_a").json()["access"]
    staff_a.is_active = False
    staff_a.save()
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert api_client.get(ME).status_code == 401


def test_existing_access_token_stops_working_when_branch_deactivated(api_client, branch_a, staff_a):
    token = _login(api_client, "staff_a").json()["access"]
    branch_a.is_active = False
    branch_a.save()
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert api_client.get(ME).status_code == 401


def test_user_with_one_active_and_one_inactive_branch_still_works(api_client, branch_a):
    other = BranchFactory(is_active=False)
    UserFactory(username="multi", branches=[branch_a, other])
    assert _login(api_client, "multi").status_code == 200
