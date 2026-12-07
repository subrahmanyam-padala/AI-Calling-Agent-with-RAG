from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class ValidationIssue(BaseModel):
    location: list[str | int]
    code: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str
    issues: list[ValidationIssue] | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


def error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    issues: list[ValidationIssue] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorDetail(code=code, message=message, request_id=request.state.request_id, issues=issues)
    )
    return JSONResponse(payload.model_dump(exclude_none=True), status_code, headers=headers)


async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(request, exc.status_code, exc.code, str(exc))


async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    issues = [ValidationIssue(location=error["loc"], code=error["type"]) for error in exc.errors()]
    return error_response(request, 422, "validation_error", "Request validation failed.", issues)


async def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:
    messages = {404: "Route not found.", 405: "Method not allowed."}
    return error_response(
        request, exc.status_code, "http_error", messages.get(exc.status_code, "Request failed."),
        headers=exc.headers,
    )


async def handle_database_error(request: Request, exc: OperationalError) -> JSONResponse:
    return error_response(request, 503, "database_unavailable", "The database could not complete the request.")
