from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken

from apps.branches.models import Branch
from apps.core.constants import Role

from .models import User


class BranchBriefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = ["id", "name", "code", "is_active"]


class MeSerializer(serializers.ModelSerializer):
    branches = BranchBriefSerializer(many=True, read_only=True)

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "role", "branches", "is_active"]
        read_only_fields = fields


# --------------------------------------------------------------------------- auth
class LoginSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["role"] = user.role
        return token

    def validate(self, attrs):
        # super() authenticates and raises AuthenticationFailed for bad credentials or
        # inactive users (ModelBackend refuses them) -> 401.
        data = super().validate(attrs)
        if not self.user.is_operational:
            raise AuthenticationFailed("User has no active branch assignment.", code="no_active_branch")
        data["user"] = MeSerializer(self.user).data
        return data


class SafeTokenRefreshSerializer(TokenRefreshSerializer):
    """Refuse to mint new tokens for users deactivated since the refresh token was issued."""

    def validate(self, attrs):
        refresh = RefreshToken(attrs["refresh"])  # raises TokenError if invalid/blacklisted
        user_id = refresh.payload.get(api_settings.USER_ID_CLAIM)
        user = User.objects.filter(pk=user_id).first()
        if user is None or not user.is_operational:
            raise AuthenticationFailed("User is inactive or has no active branch.", code="user_inactive")
        return super().validate(attrs)


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()


# ------------------------------------------------------------------ user management
class UserSerializer(serializers.ModelSerializer):
    """Read representation."""

    branches = serializers.PrimaryKeyRelatedField(many=True, read_only=True)

    class Meta:
        model = User
        fields = [
            "id", "username", "email", "first_name", "last_name", "role",
            "branches", "is_active", "last_login", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = fields


class UserWriteSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False, style={"input_type": "password"})
    branches = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Branch.objects.none(), required=False
    )

    class Meta:
        model = User
        fields = [
            "username", "email", "first_name", "last_name", "role",
            "password", "branches", "is_active",
        ]  # fmt: skip

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get("request")
        if request is not None and request.user.is_authenticated:
            actor = request.user
            # A Branch Admin can only reference branches they manage. Anything else is
            # indistinguishable from a non-existent id (400), so no existence leak.
            fields["branches"].child_relation.queryset = (
                Branch.objects.all() if actor.is_super_admin else actor.writable_branches()
            )
        return fields

    def validate_password(self, value):
        validate_password(value, user=self.instance)
        return value

    def validate_role(self, value):
        actor = self.context["request"].user
        if not actor.is_super_admin and value != Role.STAFF:
            raise PermissionDenied("Branch Admins can only create or edit Staff users.")
        return value

    def validate(self, attrs):
        actor = self.context["request"].user
        if self.instance is None:
            if "password" not in attrs:
                raise serializers.ValidationError({"password": ["This field is required."]})
            # a Branch Admin may only ever create STAFF, even if `role` is omitted
            attrs.setdefault("role", Role.STAFF)
        elif not actor.is_super_admin and self.instance.role != Role.STAFF:
            raise PermissionDenied("Branch Admins can only create or edit Staff users.")
        return attrs
