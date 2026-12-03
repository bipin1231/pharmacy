"""Queryset scoping shared by all branch-owned resources."""


class BranchScopedQuerysetMixin:
    """Restrict ``get_queryset()`` to branches the requesting user may read.

    Out-of-scope rows are simply absent from the queryset, so detail routes answer 404
    (never 403) and existence is not leaked. Super Admins are unrestricted.

    Write endpoints take the branch id from the request body; those serializers validate it
    against ``user.writable_branches()`` rather than trusting it (see the inventory and
    billing serializers).
    """

    branch_lookup = "branch"

    def get_queryset(self):
        queryset = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):
            return queryset.none()
        user = self.request.user
        if user.is_super_admin:
            return queryset
        return queryset.filter(**{f"{self.branch_lookup}__in": user.readable_branches()})
