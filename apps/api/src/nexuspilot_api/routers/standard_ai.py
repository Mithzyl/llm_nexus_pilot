"""OpenAI-style text subset with independent, non-browser authorization."""

from contextlib import aclosing
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from nexuspilot_models.errors import ModelProviderError

from nexuspilot_api.core.dependencies import (
    ModelInvocationServiceDependency,
    ProviderRegistryDependency,
)
from nexuspilot_api.core.errors import (
    AuthenticationRequiredError,
    InvalidRequestError,
    TokenizerUnavailableError,
)
from nexuspilot_api.features.identity.services.standard_identity import (
    StandardIdentity,
    standard_identity,
)
from nexuspilot_api.infrastructure.database import get_database_session_factory
from nexuspilot_api.routers.common import DatabaseSessionDependency
from nexuspilot_api.schemas.standard_ai import ChatInput
from nexuspilot_api.services.standard_ai import (
    available_models,
    complete,
    event,
    new_request,
    stream_completion,
)


def safe_error(exc):
    """Distinguish local dependency and upstream failures without exposing private details."""
    if isinstance(exc, TokenizerUnavailableError):
        return 503, {"error": {
            "type": "tokenizer_unavailable", "code": "tokenizer_unavailable",
            "message": "Local tokenizer unavailable",
        }}
    if isinstance(exc, HTTPException):
        code = exc.status_code
    elif isinstance(exc, AuthenticationRequiredError):
        code = 401
    elif isinstance(exc, RequestValidationError | InvalidRequestError):
        code = 400
    elif isinstance(exc, ModelProviderError):
        code = {
            "timeout": 504,
            "rate_limited": 503,
            "provider_not_configured": 503,
            "provider_unavailable": 503,
            "network_error": 503,
            "unsupported_capability": 400,
        }.get(exc.error_type, 502)
    else:
        code = 500
    reason = {
        400: "invalid_request",
        401: "invalid_api_key",
        403: "permission_denied",
        404: "model_not_found",
        429: "quota_exceeded",
        502: "provider_error",
        503: "provider_unavailable",
        504: "timeout",
    }.get(code, "internal_error")
    return code, {"error": {"type": reason, "message": reason.replace("_", " "), "code": reason}}


class StandardRoute(APIRoute):
    """Isolate compatibility responses from the workspace's validation envelope."""

    def get_route_handler(self):
        """Redact even errors raised while parsing the request or authenticating."""
        original = super().get_route_handler()

        async def handle(request: Request):
            """Emit a non-cacheable compatibility response for the public path only."""
            try:
                response = await original(request)
            except Exception as exc:
                status, body = safe_error(exc)
                response = JSONResponse(body, status_code=status)
            response.headers["Cache-Control"] = "no-store"
            return response

        return handle


router = APIRouter(prefix="/v1", tags=["standard-ai"], route_class=StandardRoute)
Caller = Annotated[StandardIdentity, Depends(standard_identity)]


@router.get("/models")
async def models(
    identity: Caller, db: DatabaseSessionDependency, registry: ProviderRegistryDependency
):
    """List only available, approved model identifiers and aliases."""
    routes = await available_models(db, registry, identity)
    return {
        "object": "list",
        "data": [
            {"id": name, "object": "model", "created": 0, "owned_by": "nexus"} for name in routes
        ],
    }


@router.post("/chat/completions")
async def chat(
    body: ChatInput,
    identity: Caller,
    service: ModelInvocationServiceDependency,
    factory: Annotated[Any, Depends(get_database_session_factory)],
):
    """Normalize public text, delivering errors as HTTP before the first SSE response byte."""
    payload = await new_request(service, identity, body)
    if not body.stream:
        return await complete(service, payload, body)
    frames = stream_completion(service, payload, body, factory)
    first = await anext(frames)

    async def stream():
        """Report failures after HTTP success in-band, with no false success sentinel."""
        async with aclosing(frames):
            yield first
            try:
                async for data in frames:
                    yield data
            except Exception as exc:
                yield event(safe_error(exc)[1])

    return ClosingStream(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


class ClosingStream(StreamingResponse):
    """Close both generators if the transport goes away during send, not only during anext."""

    async def stream_response(self, send):
        """Release the stream-owned transaction when an interrupted send stops iteration."""
        async with aclosing(self.body_iterator):
            await super().stream_response(send)
