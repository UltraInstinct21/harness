from collections.abc import AsyncGenerator
from types import TracebackType
from typing import Protocol, Self, runtime_checkable

from rath_cli.types import ModelMetadata, ModelRequest, StreamEvent


class ProviderError(Exception):
    """Base class for errors raised by providers."""

    default_status_code: int | None = None
    default_retryable: bool = False

    def __init__(
        self,
        message: str,
        provider: str | None = None,
        status_code: int | None = None,
        retryable: bool | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.status_code = (
            self.default_status_code if status_code is None else status_code
        )
        self.retryable = self.default_retryable if retryable is None else retryable
        self.retry_after = retry_after


class AuthenticationError(ProviderError):
    """Provider rejected the credentials (HTTP 401 / 403). Not retryable."""


class RateLimitError(ProviderError):
    """Provider rate-limited the request (HTTP 429). Retryable."""

    default_status_code = 429
    default_retryable = True


class ProviderUnavailableError(ProviderError):
    """Provider failed server-side (HTTP 5xx, e.g. Anthropic 529). Retryable."""

    default_retryable = True


class ProviderConnectionError(ProviderError):
    """Network or timeout failure talking to the provider. Retryable."""

    default_retryable = True


class InvalidRequestError(ProviderError):
    """Request is invalid (HTTP 400, e.g. bad params). Not retryable as-is."""

    default_status_code = 400


class ContextLengthError(InvalidRequestError):
    """Prompt is too long for the model's context window. Not retryable."""


class UnsupportedCapabilityError(ProviderError):
    """Model/provider does not support a requested capability.

    E.g. tools sent to a model that can't use them. Not retryable as-is:
    the request must change (or a different model must be used).
    """


@runtime_checkable
class ModelProvider(Protocol):
    @property
    def name(self) -> str:
        """Provider identifier, e.g. ``"openai"``, ``"anthropic"``, ``"ollama"``."""
        ...

    def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
        """Stream events for ``request``."""
        ...

    async def aclose(self) -> None:
        """Release underlying resources (e.g. close the HTTP client)."""
        ...

    async def __aenter__(self) -> Self:
        """Enter the async context manager; return ``self``."""
        ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Exit the async context manager, closing the provider."""
        ...


@runtime_checkable
class ContextWindowProbe(Protocol):
    """Optional capability for discovering a model's context window at startup."""

    async def probe_context_window(self, model: str, /) -> int | None: ...


@runtime_checkable
class ModelCatalogProvider(Protocol):
    """Optional capability for listing model IDs served by a provider."""

    async def list_models(self) -> tuple[str, ...]: ...


@runtime_checkable
class MetadataProvider(Protocol):
    """Optional protocol for providers that can report model capabilities."""

    def metadata(self, model: str) -> ModelMetadata:
        """Return capabilities/metadata for ``model``."""
        ...
