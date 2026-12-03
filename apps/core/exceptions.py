"""Domain exceptions and the project-wide error envelope.

Every error response has the shape::

    {"error": {"code": "insufficient_stock", "message": "...", "details": {...}}}
"""

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import ProtectedError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.serializers import as_serializer_error
from rest_framework.views import exception_handler as drf_exception_handler


class DomainError(exceptions.APIException):
    """Base class for expected business-rule failures (rendered through the envelope)."""

    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"
    default_detail = "The request conflicts with the current state of the resource."

    def __init__(self, detail=None, code=None, details=None):
        super().__init__(detail=detail, code=code)
        self.extra = details or {}


class ConflictError(DomainError):
    pass


class InsufficientStockError(DomainError):
    default_code = "insufficient_stock"
    default_detail = "Insufficient stock to fulfil the request."


class DuplicateBatchError(DomainError):
    default_code = "duplicate_batch"
    default_detail = "A batch with this number already exists for this branch and medicine."


class IdempotencyConflictError(DomainError):
    default_code = "idempotency_conflict"
    default_detail = "This Idempotency-Key was already used for a different request."


class InvoiceStateError(DomainError):
    default_code = "invoice_already_void"
    default_detail = "The invoice is not in a state that allows this operation."


class BusinessValidationError(DomainError):
    """A well-formed request that violates a business rule (HTTP 400)."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "validation_error"
    default_detail = "The request violates a business rule."


def _envelope(code, message, details=None):
    return {"error": {"code": code, "message": message, "details": details or {}}}


def _first_message(data):
    """Pull a readable message out of nested DRF error data."""
    if isinstance(data, dict):
        for value in data.values():
            return _first_message(value)
    if isinstance(data, (list, tuple)) and data:
        return _first_message(data[0])
    return str(data)


def _message(exc, response):
    """Readable message even when ``exc.detail`` is a dict (e.g. simplejwt's InvalidToken)."""
    if isinstance(exc.detail, str):
        return str(exc.detail)
    return _first_message(response.data)


def custom_exception_handler(exc, context):
    if isinstance(exc, DjangoValidationError):
        exc = exceptions.ValidationError(detail=as_serializer_error(exc))
    elif isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()
    elif isinstance(exc, ProtectedError):
        return Response(
            _envelope(
                "protected_reference",
                "This record is referenced by other records and cannot be deleted.",
            ),
            status=status.HTTP_409_CONFLICT,
        )
    elif isinstance(exc, IntegrityError):
        return Response(
            _envelope("integrity_error", "The request violates a database integrity rule."),
            status=status.HTTP_409_CONFLICT,
        )

    response = drf_exception_handler(exc, context)
    if response is None:
        return None  # genuinely unexpected -> Django's 500 handling

    if isinstance(exc, DomainError):
        code = exc.detail.code if hasattr(exc.detail, "code") else exc.default_code
        message = str(exc.detail)
        details = exc.extra
    elif isinstance(exc, exceptions.ValidationError):
        code, message, details = "validation_error", "Invalid input.", response.data
    elif isinstance(exc, (exceptions.NotAuthenticated, exceptions.AuthenticationFailed)):
        code, message, details = "not_authenticated", _message(exc, response), {}
    elif isinstance(exc, exceptions.PermissionDenied):
        code, message, details = "permission_denied", _message(exc, response), {}
    elif isinstance(exc, exceptions.NotFound):
        code, message, details = "not_found", _message(exc, response), {}
    elif isinstance(exc, exceptions.APIException):
        code = exc.default_code
        message = _first_message(response.data)
        details = {}
    else:  # pragma: no cover - defensive
        code, message, details = "error", "An error occurred.", {}

    response.data = _envelope(code, message, details)
    return response
