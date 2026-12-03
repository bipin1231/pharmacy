from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.core.constants import Role
from apps.core.permissions import IsSuperOrBranchAdmin

from . import services
from .models import User
from .serializers import (
    LoginSerializer,
    LogoutSerializer,
    MeSerializer,
    SafeTokenRefreshSerializer,
    UserSerializer,
    UserWriteSerializer,
)


@extend_schema(tags=["auth"], auth=[], summary="Obtain a JWT access/refresh pair")
class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer
    permission_classes = [AllowAny]
    authentication_classes: list = []


@extend_schema(tags=["auth"], auth=[], summary="Rotate a refresh token")
class RefreshView(TokenRefreshView):
    serializer_class = SafeTokenRefreshSerializer
    permission_classes = [AllowAny]
    authentication_classes: list = []


class LogoutView(APIView):
    """Blacklists the supplied refresh token so it can never be used again."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["auth"],
        request=LogoutSerializer,
        responses={204: OpenApiResponse(description="Refresh token blacklisted")},
        summary="Log out (blacklist refresh token)",
    )
    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            token = RefreshToken(serializer.validated_data["refresh"])
        except TokenError:
            raise ValidationError({"refresh": ["Invalid or expired refresh token."]})
        if str(token.payload.get(api_settings.USER_ID_CLAIM)) != str(request.user.pk):
            raise AuthenticationFailed("Refresh token does not belong to this user.")
        token.blacklist()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["auth"], responses=MeSerializer, summary="Current user profile")
    def get(self, request):
        return Response(MeSerializer(request.user).data)


@extend_schema_view(
    list=extend_schema(tags=["users"], summary="List users the caller may manage"),
    retrieve=extend_schema(tags=["users"]),
    create=extend_schema(
        tags=["users"],
        request=UserWriteSerializer,
        responses={201: UserSerializer},
        summary="Create a user (Branch Admin: Staff in own branches only)",
    ),
    update=extend_schema(tags=["users"], request=UserWriteSerializer, responses=UserSerializer),
    partial_update=extend_schema(tags=["users"], request=UserWriteSerializer, responses=UserSerializer),
    destroy=extend_schema(
        tags=["users"],
        summary="Deactivate a user",
        description="Users are never hard-deleted; DELETE sets `is_active=false`.",
    ),
)
class UserViewSet(viewsets.ModelViewSet):
    permission_classes = [IsSuperOrBranchAdmin]
    queryset = User.objects.prefetch_related("branches")
    filterset_fields = ["role", "is_active"]
    search_fields = ["username", "email", "first_name", "last_name"]
    ordering_fields = ["username", "created_at", "role"]

    def get_queryset(self):
        queryset = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):
            return queryset.none()
        actor = self.request.user
        if actor.is_super_admin:
            return queryset
        # Branch Admin: only Staff who share at least one of their branches.
        return queryset.filter(
            role=Role.STAFF, branches__in=actor.readable_branches()
        ).distinct()

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return UserWriteSerializer
        return UserSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = services.create_user(request.user, serializer.validated_data)
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if instance.pk == request.user.pk and data.get("is_active") is False:
            raise ValidationError({"is_active": ["You cannot deactivate your own account."]})
        user = services.update_user(request.user, instance, data)
        return Response(UserSerializer(user).data)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        services.deactivate_user(request.user, instance)
        return Response(status=status.HTTP_204_NO_CONTENT)
