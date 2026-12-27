"""Unqualified model names clients can use to delegate routing to the platform."""

from typing import Annotated, Literal, get_args

from pydantic import AfterValidator

DEFAULT_MODEL = "default"
PlatformModelName = Literal["default", "auto"]
PLATFORM_MODEL_NAMES = get_args(PlatformModelName)


def canonical_platform_model(value: str) -> str:
    """Normalize aliases before comparing durable submissions; reject unknown bare names."""
    if value not in PLATFORM_MODEL_NAMES:
        raise ValueError("Use default or auto without a provider, or a provider/model pair")
    return DEFAULT_MODEL


# Show both accepted spellings in OpenAPI. Stored Agent requests still use the original default.
PlatformModelSelection = Annotated[PlatformModelName, AfterValidator(canonical_platform_model)]
