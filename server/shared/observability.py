import json
import logging
import re
from contextvars import ContextVar
from time import monotonic
from uuid import uuid4

from fastapi.responses import PlainTextResponse

reference = ContextVar("request_id", default="")
logger = logging.getLogger("uvicorn.error")


def request_id(value):
    return value if re.fullmatch("[a-f0-9]{32}", value or "") else uuid4().hex


def install(app, service, snapshot=None):
    @app.middleware("http")
    async def observe(request, call_next):
        token = reference.set(request_id(request.headers.get("x-request-id")))
        started = monotonic()
        status = 500
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = reference.get()
            status = response.status_code
            return response
        finally:
            if request.url.path not in ("/health", "/internal/metrics"):
                route = request.scope.get("route")
                logger.info(json.dumps(dict(service=service, request_id=reference.get(),
                    route=getattr(route, "path", "unmatched"), status=status,
                    duration_ms=round(1000 * (monotonic() - started)))))
            reference.reset(token)

    @app.get("/internal/metrics", include_in_schema=False)
    def metrics():
        values = snapshot() if snapshot else {}
        values["service_ready"] = 1
        body = "".join(f"# TYPE buyzaar_{key} gauge\nbuyzaar_{key} {value}\n"
                       for key, value in values.items())
        return PlainTextResponse(body, media_type="text/plain; version=0.0.4")
