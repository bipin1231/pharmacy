from django.db import models


class Role(models.TextChoices):
    SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
    BRANCH_ADMIN = "BRANCH_ADMIN", "Branch Admin"
    STAFF = "STAFF", "Staff"
