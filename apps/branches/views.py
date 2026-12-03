from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import viewsets

from apps.core.permissions import SuperAdminWriteElseRead

from .models import Branch
from .serializers import BranchSerializer


@extend_schema_view(
    list=extend_schema(tags=["branches"], summary="List branches visible to the caller"),
    retrieve=extend_schema(tags=["branches"]),
    create=extend_schema(tags=["branches"], summary="Create a branch (Super Admin)"),
    update=extend_schema(tags=["branches"], summary="Replace a branch (Super Admin)"),
    partial_update=extend_schema(tags=["branches"], summary="Update a branch (Super Admin)"),
    destroy=extend_schema(
        tags=["branches"],
        summary="Delete a branch (Super Admin)",
        description="Returns 409 if the branch is referenced by stock, invoices or movements. "
        "Deactivate it with PATCH `is_active=false` instead.",
    ),
)
class BranchViewSet(viewsets.ModelViewSet):
    """Branch CRUD. Super Admin: everything. Branch Admin / Staff: read their own branches."""

    serializer_class = BranchSerializer
    permission_classes = [SuperAdminWriteElseRead]
    queryset = Branch.objects.all()
    filterset_fields = ["is_active"]
    search_fields = ["name", "code"]
    ordering_fields = ["name", "code", "created_at"]

    def get_queryset(self):
        queryset = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):
            return queryset.none()
        user = self.request.user
        if user.is_super_admin:
            return queryset
        return queryset.filter(pk__in=user.readable_branches().values("pk"))

    # DELETE on a referenced branch raises ProtectedError, which the project exception
    # handler renders as 409 `protected_reference`.
