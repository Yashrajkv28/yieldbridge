from __future__ import annotations

import re
import uuid
from typing import Any, TypeVar

from fastapi import HTTPException, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ValidationError

from yieldbridge_contracts import parse_json_strict
from yieldbridge_contracts.signing import DuplicateJsonKeyError, UnsafeIntegerError

REQUEST_ID_HEADER = "X-Request-ID"
SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
PROBLEM_PREFIXES = ("/api/v1", "/internal/v1")
MAX_PRIVATE_BODY_BYTES = 16_384
ModelT = TypeVar("ModelT", bound=BaseModel)


def _uses_problem(path: str) -> bool:
    return path.startswith(PROBLEM_PREFIXES)


def strict_json_body(raw: bytes, model: type[ModelT]) -> ModelT:
    """Strictly parse a bounded body after a private-route credential check."""

    if not raw or len(raw) > MAX_PRIVATE_BODY_BYTES:
        raise HTTPException(422, detail={"code": "validation_error", "message": "Request validation failed"})
    try:
        parsed = parse_json_strict(raw)
        return model.model_validate(parsed)
    except (DuplicateJsonKeyError, UnsafeIntegerError, UnicodeError, ValueError, TypeError, ValidationError) as error:
        details: list[dict[str, str | None]] = []
        if isinstance(error, ValidationError):
            details = [
                {"field": ".".join(str(part) for part in item.get("loc", ())) or None,
                 "reason": str(item.get("msg", "Invalid value"))}
                for item in error.errors()
            ]
        raise HTTPException(
            422,
            detail={"code": "validation_error", "message": "Request validation failed", "details": details},
        ) from error


def request_id_for(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else f"req_{uuid.uuid4().hex}"


def problem_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: list[dict[str, str | None]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    request_id = request_id_for(request)
    response_headers = dict(headers or {})
    response_headers[REQUEST_ID_HEADER] = request_id
    return JSONResponse(
        status_code=status_code,
        headers=response_headers,
        content={
            "error": {
                "code": code,
                "message": message,
                "request_id": request_id,
                "details": details if details is not None else [],
            }
        },
    )


async def public_http_exception_handler(request: Request, exc: HTTPException) -> Response:
    if not _uses_problem(request.url.path):
        return await http_exception_handler(request, exc)
    detail = exc.detail
    if isinstance(detail, dict):
        code = str(detail.get("code") or ("not_found" if exc.status_code == 404 else f"http_{exc.status_code}"))
        message = str(detail.get("message") or "Request failed")
        raw_details = detail.get("details", [])
        details = raw_details if isinstance(raw_details, list) else []
    else:
        code = "not_found" if exc.status_code == 404 else f"http_{exc.status_code}"
        message = "Resource not found" if exc.status_code == 404 else str(detail)
        details = []
    return problem_response(request, exc.status_code, code, message, details, exc.headers)


async def public_validation_exception_handler(request: Request, exc: RequestValidationError) -> Response:
    if not _uses_problem(request.url.path):
        return await request_validation_exception_handler(request, exc)
    issues = [
        {
            "field": ".".join(str(part) for part in error.get("loc", ())) or None,
            "reason": str(error.get("msg", "Invalid value")),
        }
        for error in exc.errors()
    ]
    return problem_response(
        request,
        422,
        "validation_error",
        "Request validation failed",
        issues,
    )


async def public_unhandled_exception_handler(request: Request, exc: Exception) -> Response:
    if not _uses_problem(request.url.path):
        raise exc
    return problem_response(request, 500, "internal_error", "An internal error occurred")


async def request_id_middleware(request: Request, call_next: Any) -> Response:
    provided = request.headers.get(REQUEST_ID_HEADER)
    request.state.request_id = provided if provided and SAFE_REQUEST_ID.fullmatch(provided) else f"req_{uuid.uuid4().hex}"
    response = await call_next(request)
    response.headers[REQUEST_ID_HEADER] = request.state.request_id
    return response
