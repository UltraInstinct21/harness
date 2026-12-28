"""Normalized provider exceptions.

The canonical definitions live in :mod:`rath_cli.provider.base`; this module
re-exports them for callers that prefer a dedicated exceptions module.
"""

from rath_cli.provider.base import (
    AuthenticationError,
    ContextLengthError,
    InvalidRequestError,
    ProviderConnectionError,
    ProviderError,
    ProviderUnavailableError,
    RateLimitError,
    UnsupportedCapabilityError,
)

__all__ = [
    "AuthenticationError",
    "ContextLengthError",
    "InvalidRequestError",
    "ProviderConnectionError",
    "ProviderError",
    "ProviderUnavailableError",
    "RateLimitError",
    "UnsupportedCapabilityError",
]
