"""Public HTTP error mapping."""

import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from api_schemas import ErrorResponse
from repositories.memory_repository import ConflictError, PrivateResourceNotFound
from repositories.supabase_repository import SupabaseInvalidInput, SupabaseUnauthorized, SupabaseUnavailable
from services.distance_provider import DistanceProviderUnavailable

logger = logging.getLogger(__name__)


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def error_response(status: int, code: str, message: str, headers=None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}},
                        headers=headers)


def documented_errors(*statuses: int) -> dict:
    return {
        status: {
            "model": ErrorResponse,
            "description": HTTPStatus(status).phrase,
        }
        for status in statuses
    }


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(APIError)
    async def api_error(_: Request, exc: APIError):
        return error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError):
        # Do not echo submitted fields, Pydantic input values, or validator internals.
        return error_response(422, "invalid_input", "Request does not match the documented schema.")

    @app.exception_handler(PrivateResourceNotFound)
    async def missing(_: Request, exc: PrivateResourceNotFound):
        return error_response(404, "not_found", str(exc))

    @app.exception_handler(ConflictError)
    async def conflict(_: Request, exc: ConflictError):
        return error_response(409, "conflict", str(exc))

    @app.exception_handler(SupabaseUnavailable)
    async def storage_unavailable(_: Request, exc: SupabaseUnavailable):
        return error_response(503, "storage_unavailable", "Account data is temporarily unavailable.")

    @app.exception_handler(SupabaseUnauthorized)
    async def auth_failed(_: Request, exc: SupabaseUnauthorized):
        return error_response(401, "invalid_identity", "The user session is invalid or expired.")

    @app.exception_handler(SupabaseInvalidInput)
    async def invalid_storage_input(_: Request, exc: SupabaseInvalidInput):
        return error_response(422, "invalid_input", "Request does not match the documented schema.")

    @app.exception_handler(DistanceProviderUnavailable)
    async def routing_unavailable(_: Request, exc: DistanceProviderUnavailable):
        logger.warning("Configured walking network unavailable", exc_info=exc)
        return error_response(503, "distance_unavailable", "Walking network is unavailable.")

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        return error_response(exc.status_code, "http_error", HTTPStatus(exc.status_code).phrase,
                              exc.headers)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception):
        logger.error("Unexpected application error", exc_info=exc)
        return error_response(500, "internal_error", "An unexpected server error occurred.")
