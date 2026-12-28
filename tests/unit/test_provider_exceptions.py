import pytest

from rath_cli.provider import ProviderError as PackageProviderError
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
from rath_cli.provider.exceptions import ProviderError as ModuleProviderError


def test_provider_error_defaults() -> None:
    err = ProviderError("boom")

    assert err.message == "boom"
    assert str(err) == "boom"
    assert err.provider is None
    assert err.status_code is None
    assert err.retryable is False
    assert isinstance(err, Exception)


def test_provider_error_stores_all_fields() -> None:
    err = ProviderError(
        "upstream unavailable",
        provider="openrouter",
        status_code=503,
        retryable=True,
    )

    assert err.message == "upstream unavailable"
    assert err.provider == "openrouter"
    assert err.status_code == 503
    assert err.retryable is True


def test_authentication_error_is_not_retryable() -> None:
    for status_code in (401, 403):
        err = AuthenticationError(
            "invalid api key", provider="openai", status_code=status_code
        )

        assert isinstance(err, ProviderError)
        assert err.provider == "openai"
        assert err.status_code == status_code
        assert err.retryable is False

    assert AuthenticationError("bad key").retryable is False


def test_rate_limit_error_is_retryable() -> None:
    err = RateLimitError("slow down", provider="openai")

    assert isinstance(err, ProviderError)
    assert err.provider == "openai"
    assert err.status_code == 429
    assert err.retryable is True
    assert err.retry_after is None


def test_rate_limit_error_stores_retry_after() -> None:
    err = RateLimitError("slow down", provider="openai", retry_after=30.0)

    assert err.retry_after == 30.0
    assert err.retryable is True


def test_provider_unavailable_error_is_retryable() -> None:
    for status_code in (500, 502, 503, 529):
        err = ProviderUnavailableError(
            "overloaded", provider="anthropic", status_code=status_code
        )

        assert isinstance(err, ProviderError)
        assert err.provider == "anthropic"
        assert err.status_code == status_code
        assert err.retryable is True

    assert ProviderUnavailableError("overloaded").retryable is True


def test_invalid_request_error_is_not_retryable() -> None:
    err = InvalidRequestError("bad params", provider="openai")

    assert isinstance(err, ProviderError)
    assert err.provider == "openai"
    assert err.status_code == 400
    assert err.retryable is False


def test_context_length_error_is_invalid_request() -> None:
    err = ContextLengthError("prompt too long", provider="openai")

    assert isinstance(err, InvalidRequestError)
    assert isinstance(err, ProviderError)
    assert err.status_code == 400
    assert err.retryable is False


def test_unsupported_capability_error_is_not_retryable() -> None:
    err = UnsupportedCapabilityError(
        "model does not support tool calling", provider="openai"
    )

    assert isinstance(err, ProviderError)
    assert err.provider == "openai"
    assert err.retryable is False


def test_provider_connection_error_is_retryable() -> None:
    err = ProviderConnectionError("timed out", provider="openai")

    assert isinstance(err, ProviderError)
    assert err.provider == "openai"
    assert err.status_code is None
    assert err.retryable is True


def test_subclasses_catchable_as_provider_error() -> None:
    with pytest.raises(ProviderError):
        raise AuthenticationError("nope")

    with pytest.raises(ProviderError):
        raise RateLimitError("slow down")

    with pytest.raises(ProviderError):
        raise ProviderConnectionError("offline")

    with pytest.raises(ProviderError):
        raise ProviderUnavailableError("overloaded")

    with pytest.raises(InvalidRequestError):
        raise ContextLengthError("prompt too long")

    with pytest.raises(ProviderError):
        raise UnsupportedCapabilityError("no tools")


def test_reexported_from_exceptions_module_and_package() -> None:
    assert ModuleProviderError is ProviderError
    assert PackageProviderError is ProviderError
