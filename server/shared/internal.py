"""Credentials for requests on the private Compose network."""
import os
from hmac import compare_digest

from shared.observability import reference
from fastapi import Header, HTTPException


def headers_for(caller: str):
    token = os.getenv(f"{caller}_INTERNAL_TOKEN", "")
    if len(token) < 32:
        raise HTTPException(503, "Internal authentication is not configured")
    return {"X-Service-Token": token, "X-Request-ID": reference.get()}


def require_service(caller: str):
    def authenticate(x_service_token: str = Header("")):
        expected = headers_for(caller)["X-Service-Token"]
        if not compare_digest(x_service_token.encode(), expected.encode()):
            raise HTTPException(403, "Service authentication required")
    return authenticate
