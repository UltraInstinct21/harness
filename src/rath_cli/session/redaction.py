"""Credential filtering for durable CLI history."""

import re

_CREDENTIAL = re.compile(
    r"(?i)(?:authorization|(?:[\w-]+[_-])?api[_-]?key|access[_-]?token|password|secret)"
)
_ASSIGNMENT = re.compile(
    r"""(?i)(\b(?:authorization|[\w-]*api[_-]?key|access[_-]?token|password|secret)["']?\s*[:=]\s*["']?)(?:bearer\s+|basic\s+)?[^\s"',}]+"""
)
_AUTH_HEADER = re.compile(r"""(?i)(\bauthorization["']?\s*[:=]\s*["']?)[^\r\n"']+""")
_BEARER = re.compile(r"(?i)\bBearer\s+\S+|\bsk-[\w-]{12,}")


def redact_text(value: str, secrets: tuple[str, ...] = ()) -> str:
    """Best effort protection for pasted credentials and local provider keys."""
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[redacted]")
    value = _AUTH_HEADER.sub(r"\1[redacted]", value)
    return _BEARER.sub("[redacted]", _ASSIGNMENT.sub(r"\1[redacted]", value))


def redact(value: object, secrets: tuple[str, ...]) -> object:
    if isinstance(value, dict):
        return {
            k: "[redacted]" if _CREDENTIAL.fullmatch(k) else redact(v, secrets)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v, secrets) for v in value]
    if isinstance(value, str):
        return redact_text(value, secrets)
    return value
