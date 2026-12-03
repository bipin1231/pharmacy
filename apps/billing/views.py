from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    extend_schema,
    extend_schema_view,
)
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.mixins import BranchScopedQuerysetMixin
from apps.core.permissions import IsSuperOrBranchAdmin

from . import services
from .filters import InvoiceFilter
from .models import Invoice
from .serializers import InvoiceCreateSerializer, InvoiceSerializer, VoidSerializer

IDEMPOTENCY_HEADER = OpenApiParameter(
    name="Idempotency-Key",
    type=str,
    location=OpenApiParameter.HEADER,
    required=False,
    description="Unique per sale attempt. Replaying the same key with the same body returns the "
    "original invoice (200) and never deducts stock again. Same key + different body -> 409.",
)

ERRORS = {
    400: {"description": "Validation error (e.g. discount > subtotal, inactive medicine)"},
    401: {"description": "Not authenticated"},
    403: {"description": "Role not allowed"},
    404: {"description": "Not found or outside your branches"},
    409: {"description": "Conflict: insufficient_stock / idempotency_conflict / invoice_already_void"},
}


@extend_schema_view(
    list=extend_schema(
        tags=["billing"],
        summary="List invoices (Staff: only ones they created)",
        responses={200: InvoiceSerializer(many=True)},
    ),
    retrieve=extend_schema(tags=["billing"], summary="Retrieve an invoice", responses={200: InvoiceSerializer}),
)
class InvoiceViewSet(
    BranchScopedQuerysetMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [IsAuthenticated]
    queryset = Invoice.objects.select_related("branch", "created_by").prefetch_related(
        "items__medicine", "items__allocations__batch"
    )
    filterset_class = InvoiceFilter
    search_fields = ["invoice_number", "customer_name", "customer_phone"]
    ordering_fields = ["created_at", "total_amount", "invoice_number"]

    def get_permissions(self):
        if self.action == "void":
            return [IsSuperOrBranchAdmin()]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.action == "create":
            return InvoiceCreateSerializer
        if self.action == "void":
            return VoidSerializer
        return InvoiceSerializer

    def get_queryset(self):
        queryset = super().get_queryset()  # branch scoping (out of scope -> 404)
        if getattr(self, "swagger_fake_view", False):
            return queryset
        user = self.request.user
        if user.is_pharmacy_staff:
            queryset = queryset.filter(created_by=user)  # Staff see only their own invoices
        return queryset

    @extend_schema(
        tags=["billing"],
        parameters=[IDEMPOTENCY_HEADER],
        request=InvoiceCreateSerializer,
        responses={201: InvoiceSerializer, 200: InvoiceSerializer, **ERRORS},
        summary="Create an invoice (atomic, FEFO stock deduction)",
        description="Merges duplicate lines, locks the branch's batches in a deterministic order, "
        "allocates first-expiry-first-out (expired batches are skipped), computes all totals "
        "server-side and writes the invoice, items, allocations, stock deductions and SALE ledger "
        "entries in one transaction. If any line is short, nothing is persisted (409). "
        "Returns 200 (not 201) when an `Idempotency-Key` replay returns the original invoice.",
        examples=[
            OpenApiExample(
                "Two-line sale",
                request_only=True,
                value={
                    "branch": 1,
                    "customer_name": "John Doe",
                    "discount_amount": "5.00",
                    "tax_amount": "0.00",
                    "items": [{"medicine": 10, "quantity": 2}, {"medicine": 12, "quantity": 1}],
                },
            ),
            OpenApiExample(
                "Insufficient stock",
                response_only=True,
                status_codes=["409"],
                value={
                    "error": {
                        "code": "insufficient_stock",
                        "message": "Insufficient stock for one or more items.",
                        "details": {"items": [{"medicine": 12, "requested": 5, "available": 2}]},
                    }
                },
            ),
        ],
    )
    def create(self, request, *args, **kwargs):
        serializer = InvoiceCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        invoice, created = services.create_invoice(
            request.user,
            serializer.validated_data,
            idempotency_key=request.headers.get("Idempotency-Key"),
        )
        data = InvoiceSerializer(self.get_queryset().get(pk=invoice.pk)).data
        if created:
            return Response(data, status=status.HTTP_201_CREATED)
        return Response(data, status=status.HTTP_200_OK, headers={"Idempotent-Replayed": "true"})

    @extend_schema(
        tags=["billing"],
        request=VoidSerializer,
        responses={200: InvoiceSerializer, **ERRORS},
        summary="Void an invoice and restore stock (admins)",
        description="Locks the invoice, restores stock to the exact batches it was drawn from and "
        "writes VOID_RETURN ledger entries, all atomically. A second void returns 409 "
        "`invoice_already_void`.",
        examples=[OpenApiExample("Void", request_only=True, value={"reason": "Customer returned order"})],
    )
    @action(detail=True, methods=["post"], url_path="void")
    def void(self, request, pk=None):
        invoice = self.get_object()  # branch-scoped: out-of-scope -> 404
        serializer = VoidSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.void_invoice(request.user, invoice, serializer.validated_data.get("reason", ""))
        return Response(InvoiceSerializer(self.get_queryset().get(pk=invoice.pk)).data)
