from drf_spectacular.utils import OpenApiExample, extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.mixins import BranchScopedQuerysetMixin
from apps.core.permissions import AdminWriteElseRead

from . import services
from .filters import BatchFilter, MovementFilter
from .models import InventoryBatch, StockMovement
from .serializers import (
    AdjustResponseSerializer,
    AdjustSerializer,
    BatchCreateSerializer,
    BatchSerializer,
    BatchUpdateSerializer,
    StockMovementSerializer,
)

ERROR_RESPONSES = {
    400: {"description": "Validation error"},
    403: {"description": "Role not allowed (Staff cannot write stock)"},
    404: {"description": "Not found or outside your branches"},
    409: {"description": "Conflict: duplicate batch / insufficient stock"},
}


@extend_schema_view(
    list=extend_schema(tags=["inventory"], summary="List batches in your branches"),
    retrieve=extend_schema(tags=["inventory"], summary="Retrieve a batch"),
    create=extend_schema(
        tags=["inventory"],
        request=BatchCreateSerializer,
        responses={201: BatchSerializer, **ERROR_RESPONSES},
        summary="Receive a new batch (admins)",
        description="Creates the batch and a PURCHASE ledger entry. 409 `duplicate_batch` if the "
        "batch number already exists for this branch and medicine.",
        examples=[
            OpenApiExample(
                "Receive stock",
                request_only=True,
                value={
                    "branch": 1,
                    "medicine": 10,
                    "batch_number": "B-2026-01",
                    "expiry_date": "2027-06-30",
                    "quantity": 100,
                    "cost_price": "2.50",
                },
            )
        ],
    ),
    partial_update=extend_schema(
        tags=["inventory"],
        request=BatchUpdateSerializer,
        responses={200: BatchSerializer, **ERROR_RESPONSES},
        summary="Edit expiry date / cost price (quantity is read-only here)",
    ),
)
class BatchViewSet(
    BranchScopedQuerysetMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [AdminWriteElseRead]
    queryset = InventoryBatch.objects.select_related("branch", "medicine")
    filterset_class = BatchFilter
    search_fields = ["batch_number", "medicine__name", "medicine__sku"]
    ordering_fields = ["expiry_date", "quantity", "received_at", "created_at"]
    http_method_names = ["get", "post", "patch", "head", "options"]  # no PUT / DELETE

    def get_serializer_class(self):
        if self.action == "create":
            return BatchCreateSerializer
        if self.action == "partial_update":
            return BatchUpdateSerializer
        if self.action == "adjust":
            return AdjustSerializer
        return BatchSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        batch = services.receive_batch(user=request.user, **serializer.validated_data)
        batch = self.get_queryset().get(pk=batch.pk)
        return Response(BatchSerializer(batch).data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(BatchSerializer(self.get_queryset().get(pk=instance.pk)).data)

    @extend_schema(
        tags=["inventory"],
        request=AdjustSerializer,
        responses={200: AdjustResponseSerializer, **ERROR_RESPONSES},
        summary="Adjust a batch's quantity (admins)",
        description="Applies a signed delta under a row lock and always writes an ADJUSTMENT "
        "ledger entry. 409 `insufficient_stock` if it would drop the batch below zero.",
        examples=[
            OpenApiExample(
                "Write off damaged units",
                request_only=True,
                value={"quantity_change": -3, "reason": "Damaged in storage"},
            )
        ],
    )
    @action(detail=True, methods=["post"], url_path="adjust")
    def adjust(self, request, pk=None):
        batch = self.get_object()  # branch-scoped: out-of-scope -> 404
        serializer = AdjustSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        locked, movement = services.adjust_stock(
            user=request.user,
            batch=batch,
            quantity_change=serializer.validated_data["quantity_change"],
            reason=serializer.validated_data["reason"],
        )
        batch_obj = self.get_queryset().get(pk=locked.pk)
        movement = StockMovement.objects.select_related(
            "medicine", "branch", "batch", "created_by"
        ).get(pk=movement.pk)
        return Response(
            {
                "batch": BatchSerializer(batch_obj).data,
                "movement": StockMovementSerializer(movement).data,
            }
        )


@extend_schema_view(
    list=extend_schema(tags=["inventory"], summary="Read-only stock ledger"),
    retrieve=extend_schema(tags=["inventory"], summary="Retrieve a ledger entry"),
)
class StockMovementViewSet(BranchScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """Append-only ledger: no write endpoints exist."""

    serializer_class = StockMovementSerializer
    permission_classes = [IsAuthenticated]
    queryset = StockMovement.objects.select_related("medicine", "branch", "batch", "created_by")
    filterset_class = MovementFilter
    search_fields = ["reason", "batch__batch_number", "medicine__name"]
    ordering_fields = ["created_at", "quantity_change"]
