import json

import pytest
from django.contrib import admin
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.management import call_command
from django.db import IntegrityError
from django.db.models import ProtectedError
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.billing.models import Invoice, InvoiceItem, InvoiceItemAllocation
from apps.branches.models import Branch
from apps.core.constants import Role
from apps.core.exceptions import custom_exception_handler
from apps.inventory.models import InventoryBatch, StockMovement
from apps.medicines.models import Category, Medicine

from .helpers import error_code

pytestmark = pytest.mark.django_db


# ------------------------------------------------------------------ project health
def test_system_checks_pass():
    call_command("check")  # also runs the admin and URL checks


def test_migrations_are_in_sync_with_models():
    """Fails (SystemExit) if any model change is missing from the committed migrations."""
    call_command("makemigrations", check=True, dry_run=True, verbosity=0)


# ------------------------------------------------------------------ error envelope
def test_validation_errors_use_the_envelope_with_field_details(admin_a_client):
    response = admin_a_client.post("/api/v1/categories/", {}, format="json")
    assert response.status_code == 400
    body = response.json()["error"]
    assert body["code"] == "validation_error" and body["message"]
    assert "name" in body["details"]


def test_not_authenticated_envelope(api_client):
    response = api_client.get("/api/v1/medicines/")
    assert response.status_code == 401
    assert set(response.json()) == {"error"}
    assert set(response.json()["error"]) == {"code", "message", "details"}


def test_invalid_token_is_401_with_envelope(api_client):
    api_client.credentials(HTTP_AUTHORIZATION="Bearer not.a.token")
    response = api_client.get("/api/v1/medicines/")
    assert response.status_code == 401 and error_code(response) == "not_authenticated"


def test_unsupported_method_uses_the_envelope(super_client):
    response = super_client.put("/api/v1/inventory/movements/1/", {}, format="json")
    assert response.status_code == 405
    assert set(response.json()["error"]) == {"code", "message", "details"}


def test_handler_maps_domain_and_database_errors():
    protected = custom_exception_handler(ProtectedError("x", set()), {})
    assert protected.status_code == 409 and protected.data["error"]["code"] == "protected_reference"
    integrity = custom_exception_handler(IntegrityError("x"), {})
    assert integrity.status_code == 409 and integrity.data["error"]["code"] == "integrity_error"
    django_validation = custom_exception_handler(DjangoValidationError("bad"), {})
    assert django_validation.status_code == 400 and django_validation.data["error"]["code"] == "validation_error"


def test_handler_leaves_unexpected_exceptions_to_django():
    assert custom_exception_handler(RuntimeError("boom"), {}) is None  # genuine bugs stay 500s


def test_page_size_is_capped(admin_a_client):
    assert admin_a_client.get("/api/v1/categories/", {"page_size": 10_000}).status_code == 200
    from apps.core.pagination import StandardPagination

    assert StandardPagination.max_page_size == 100


# ------------------------------------------------------------------ Swagger / OpenAPI
EXPECTED_PATHS = [
    "/api/v1/auth/login/", "/api/v1/auth/refresh/", "/api/v1/auth/logout/", "/api/v1/auth/me/",
    "/api/v1/users/", "/api/v1/users/{id}/", "/api/v1/branches/", "/api/v1/branches/{id}/",
    "/api/v1/categories/", "/api/v1/medicines/", "/api/v1/medicines/{id}/",
    "/api/v1/inventory/batches/", "/api/v1/inventory/batches/{id}/",
    "/api/v1/inventory/batches/{id}/adjust/", "/api/v1/inventory/movements/",
    "/api/v1/invoices/", "/api/v1/invoices/{id}/", "/api/v1/invoices/{id}/void/",
]  # fmt: skip


def test_openapi_schema_documents_every_endpoint_with_jwt_auth():
    response = APIClient().get("/api/schema/", {"format": "json"})
    assert response.status_code == 200
    schema = json.loads(response.content)
    assert schema["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    missing = [path for path in EXPECTED_PATHS if path not in schema["paths"]]
    assert not missing, f"undocumented endpoints: {missing}"

    create_invoice = schema["paths"]["/api/v1/invoices/"]["post"]
    assert any(p["name"] == "Idempotency-Key" for p in create_invoice["parameters"])
    assert {"201", "400", "401", "403", "404", "409"} <= set(create_invoice["responses"])


@pytest.mark.parametrize("url", ["/api/docs/", "/api/redoc/"])
def test_swagger_ui_and_redoc_load(url):
    assert APIClient().get(url).status_code == 200


# ------------------------------------------------------------------ Django admin
@pytest.mark.parametrize(
    "model",
    [User, Branch, Category, Medicine, InventoryBatch, StockMovement, Invoice, InvoiceItemAllocation],
)
def test_models_are_registered_in_the_admin(model):
    assert admin.site.is_registered(model)


def test_invoice_items_are_managed_through_the_invoice_admin_inline():
    inlines = [i.model for i in admin.site._registry[Invoice].inlines]
    assert InvoiceItem in inlines


def test_admin_changelists_render(client, super_admin):
    super_admin.is_staff = True
    super_admin.is_superuser = True
    super_admin.save()
    client.force_login(super_admin)
    for name in ("accounts/user", "branches/branch", "medicines/medicine", "inventory/inventorybatch",
                 "inventory/stockmovement", "billing/invoice"):  # fmt: skip
        assert client.get(f"/admin/{name}/").status_code == 200, name


# ------------------------------------------------------------------ seed_demo_data
def test_seed_demo_data_creates_a_usable_dataset_and_is_idempotent():
    call_command("seed_demo_data", verbosity=0)
    counts = (Branch.objects.count(), User.objects.count(), Medicine.objects.count(),
              InventoryBatch.objects.count(), StockMovement.objects.count())  # fmt: skip
    assert counts == (2, 5, 7, 18, 18)  # every batch has its PURCHASE ledger row

    assert set(User.objects.values_list("role", flat=True)) == set(Role.values)
    assert User.objects.get(username="superadmin").branches.count() == 0
    assert User.objects.get(username="staff_ktm").branches.get().code == "KTM"

    call_command("seed_demo_data", verbosity=0)  # second run must not duplicate anything
    assert (Branch.objects.count(), User.objects.count(), Medicine.objects.count(),
            InventoryBatch.objects.count(), StockMovement.objects.count()) == counts  # fmt: skip

    client = APIClient()
    login = client.post("/api/v1/auth/login/", {"username": "admin_ktm", "password": "Demo-pass-123"}, format="json")
    assert login.status_code == 200 and login.json()["user"]["role"] == Role.BRANCH_ADMIN
