"""Domain errors and the DRF exception handler that renders every error the same way.

Every error response has the shape::

    {"error": {"code": "<machine_readable>", "message": "<human readable>", "details": {...}}}
"""

from __future__ import annotations

import logging
from typing import Any

from rest_framework import exceptions as drf_exceptions
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)


class ServiceError(Exception):
    """Base class for errors the API reports to clients with a specific status/code."""

    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    code = "internal_error"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class UpstreamUnavailable(ServiceError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "upstream_unavailable"


def error_payload(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def api_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    if isinstance(exc, ServiceError):
        if exc.status_code >= 500:
            logger.warning("Service error %s: %s", exc.code, exc.message)
        return Response(error_payload(exc.code, exc.message, exc.details), status=exc.status_code)

    response = drf_exception_handler(exc, context)
    if response is None:
        return None  # let Django turn it into a 500 (and log the traceback)

    if isinstance(exc, drf_exceptions.ValidationError):
        response.data = error_payload("invalid_request", "The request parameters are invalid.", response.data)
    elif isinstance(exc, drf_exceptions.APIException):
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        details = {"wait_seconds": exc.wait} if isinstance(exc, drf_exceptions.Throttled) and exc.wait else {}
        response.data = error_payload(str(exc.default_code), detail, details)
    else:  # Http404 / PermissionDenied converted by DRF
        response.data = error_payload("error", str(response.data.get("detail", "Error")))
    return response
