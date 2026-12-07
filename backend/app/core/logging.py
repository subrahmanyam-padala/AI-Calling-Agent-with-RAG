import json
import logging
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from fastapi import Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from backend.app.core.errors import error_response

logger = logging.getLogger("calling_agent")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "event": record.getMessage(),
            **getattr(record, "fields", {}),
        })


def configure_logging(level: str) -> None:
    logger.setLevel(level)
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)


async def log_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
    request_id = uuid4().hex
    request.state.request_id = request_id
    started_at = perf_counter()
    error_type = None
    try:
        response = await call_next(request)
    except Exception as exc:
        error_type = type(exc).__name__
        response = error_response(request, 500, "internal_error", "The request could not be completed.")

    response.headers["X-Request-ID"] = request_id
    fields = {
        "request_id": request_id,
        "method": request.method,
        "route": getattr(request.scope.get("route"), "path", None),
        "status": response.status_code,
        "duration_ms": round((perf_counter() - started_at) * 1000, 2),
    }
    if error_type:
        fields["error_type"] = error_type
    level = logging.ERROR if response.status_code >= 500 else logging.INFO
    logger.log(level, "http_request", extra={"fields": fields})
    return response
