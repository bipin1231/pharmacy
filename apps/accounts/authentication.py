from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication


class OperationalJWTAuthentication(JWTAuthentication):
    """JWT auth that also rejects users who can no longer transact.

    simplejwt already rejects ``is_active=False`` users on every request. We additionally
    reject Branch Admins / Staff whose branches have all been deactivated, so a deactivated
    branch locks its users out even if they hold a still-valid access token.
    """

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        if not user.is_operational:
            raise AuthenticationFailed("User has no active branch assignment.", code="no_active_branch")
        return user
