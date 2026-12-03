from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.response import Response

from apps.core.permissions import AdminWriteElseRead

from .filters import MedicineFilter
from .models import Category, Medicine
from .selectors import medicines_with_stock
from .serializers import CategorySerializer, MedicineSerializer


@extend_schema_view(
    list=extend_schema(tags=["categories"]),
    retrieve=extend_schema(tags=["categories"]),
    create=extend_schema(tags=["categories"]),
    update=extend_schema(tags=["categories"]),
    partial_update=extend_schema(tags=["categories"]),
    destroy=extend_schema(
        tags=["categories"], description="409 `protected_reference` if medicines use the category."
    ),
)
class CategoryViewSet(viewsets.ModelViewSet):
    serializer_class = CategorySerializer
    permission_classes = [AdminWriteElseRead]
    queryset = Category.objects.all()
    search_fields = ["name"]
    ordering_fields = ["name", "created_at"]


@extend_schema_view(
    list=extend_schema(
        tags=["medicines"],
        summary="List medicines (active only unless `is_active` is given)",
        description="`total_quantity` and `nearest_expiry` are computed over the caller's "
        "authorised branches from sellable (unexpired, in-stock) batches.",
    ),
    retrieve=extend_schema(tags=["medicines"]),
    create=extend_schema(tags=["medicines"], summary="Create a medicine (admins)"),
    update=extend_schema(tags=["medicines"]),
    partial_update=extend_schema(tags=["medicines"]),
    destroy=extend_schema(
        tags=["medicines"],
        summary="Soft-delete a medicine",
        description="Sets `is_active=false`; history and batches are preserved. "
        "Re-activate with PATCH `is_active=true`.",
    ),
)
class MedicineViewSet(viewsets.ModelViewSet):
    serializer_class = MedicineSerializer
    permission_classes = [AdminWriteElseRead]
    queryset = Medicine.objects.all()
    filterset_class = MedicineFilter
    search_fields = ["name", "generic_name", "sku"]
    ordering_fields = ["name", "sku", "price", "created_at", "total_quantity", "nearest_expiry"]

    def get_queryset(self):
        queryset = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):
            return queryset.none()
        if self.action == "list" and "is_active" not in self.request.query_params:
            queryset = queryset.filter(is_active=True)
        return medicines_with_stock(self.request.user, queryset)

    def _annotated(self, instance):
        return medicines_with_stock(self.request.user).get(pk=instance.pk)

    def perform_create(self, serializer):
        instance = serializer.save()
        serializer.instance = self._annotated(instance)

    def perform_update(self, serializer):
        instance = serializer.save()
        serializer.instance = self._annotated(instance)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if instance.is_active:
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)
