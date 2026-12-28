"""Model pricing catalog and reported-vs-estimated usage accounting."""

from collections.abc import Mapping
from dataclasses import dataclass

from rath_cli.types import FrozenModel, Usage


class ModelPricing(FrozenModel):
    """Per-million-token USD pricing for a model family (estimates only)."""

    input_per_million: float
    output_per_million: float
    cache_read_per_million: float | None = None


# Reference list prices (USD per 1M tokens) matched against normalized model slugs.
# Always treated as estimates; unknown/local models return None.
_MODEL_PRICING: tuple[tuple[str, ModelPricing], ...] = (
    (
        "claude-opus-4",
        ModelPricing(
            input_per_million=15.0,
            output_per_million=75.0,
            cache_read_per_million=1.5,
        ),
    ),
    (
        "claude-sonnet-4",
        ModelPricing(
            input_per_million=3.0,
            output_per_million=15.0,
            cache_read_per_million=0.3,
        ),
    ),
    (
        "claude-3-5-sonnet",
        ModelPricing(
            input_per_million=3.0,
            output_per_million=15.0,
            cache_read_per_million=0.3,
        ),
    ),
    (
        "claude-3.5-sonnet",
        ModelPricing(
            input_per_million=3.0,
            output_per_million=15.0,
            cache_read_per_million=0.3,
        ),
    ),
    (
        "claude-haiku-4",
        ModelPricing(
            input_per_million=0.8,
            output_per_million=4.0,
            cache_read_per_million=0.08,
        ),
    ),
    (
        "claude-3-5-haiku",
        ModelPricing(
            input_per_million=0.8,
            output_per_million=4.0,
            cache_read_per_million=0.08,
        ),
    ),
    (
        "gpt-5",
        ModelPricing(
            input_per_million=1.25,
            output_per_million=10.0,
            cache_read_per_million=0.125,
        ),
    ),
    (
        "gpt-4.1-mini",
        ModelPricing(
            input_per_million=0.4,
            output_per_million=1.6,
            cache_read_per_million=0.1,
        ),
    ),
    (
        "gpt-4.1",
        ModelPricing(
            input_per_million=2.0,
            output_per_million=8.0,
            cache_read_per_million=0.5,
        ),
    ),
    (
        "gpt-4o-mini",
        ModelPricing(
            input_per_million=0.15,
            output_per_million=0.6,
            cache_read_per_million=0.075,
        ),
    ),
    (
        "gpt-4o",
        ModelPricing(
            input_per_million=2.5,
            output_per_million=10.0,
            cache_read_per_million=1.25,
        ),
    ),
    (
        "o3-mini",
        ModelPricing(
            input_per_million=1.1,
            output_per_million=4.4,
            cache_read_per_million=0.55,
        ),
    ),
    (
        "o4-mini",
        ModelPricing(
            input_per_million=1.1,
            output_per_million=4.4,
            cache_read_per_million=0.275,
        ),
    ),
    (
        "o3",
        ModelPricing(
            input_per_million=2.0,
            output_per_million=8.0,
            cache_read_per_million=0.5,
        ),
    ),
    (
        "gemini-2.5-pro",
        ModelPricing(
            input_per_million=1.25,
            output_per_million=10.0,
            cache_read_per_million=0.3125,
        ),
    ),
    (
        "gemini-2.5-flash",
        ModelPricing(
            input_per_million=0.15,
            output_per_million=0.6,
            cache_read_per_million=0.0375,
        ),
    ),
    (
        "deepseek-reasoner",
        ModelPricing(
            input_per_million=0.55,
            output_per_million=2.19,
            cache_read_per_million=0.14,
        ),
    ),
    (
        "deepseek-chat",
        ModelPricing(
            input_per_million=0.27,
            output_per_million=1.1,
            cache_read_per_million=0.07,
        ),
    ),
)


def lookup_pricing(
    model: str,
    *,
    custom_pricing: Mapping[str, ModelPricing] | None = None,
) -> ModelPricing | None:
    """Look up estimated USD pricing for ``model``, or ``None`` if unknown/free."""
    raw = model.strip().lower()
    slug = raw.rsplit("/", 1)[-1]
    if slug.endswith(("-free", ":free")):
        return ModelPricing(
            input_per_million=0.0,
            output_per_million=0.0,
            cache_read_per_million=0.0,
        )

    if custom_pricing:
        for key, pricing in custom_pricing.items():
            if key.strip().lower() in (raw, slug):
                return pricing

    for prefix, pricing in _MODEL_PRICING:
        if slug.startswith(prefix):
            return pricing
    return None


def estimate_cost_usd(
    model: str,
    usage: Usage,
    *,
    custom_pricing: Mapping[str, ModelPricing] | None = None,
) -> float | None:
    """Estimate monetary cost in USD from provider-reported ``usage``.

    ``usage.prompt_tokens`` includes ``usage.cached_tokens`` in both OpenAI and
    Anthropic normalizers, so cached reads are discounted from full-price input.
    Returns ``None`` when pricing for ``model`` is unknown or no input/output
    counts were reported.
    """
    pricing = lookup_pricing(model, custom_pricing=custom_pricing)
    if pricing is None:
        return None
    if usage.prompt_tokens is None and usage.completion_tokens is None:
        return None

    total_input = usage.prompt_tokens or 0
    cached = min(total_input, usage.cached_tokens or 0)
    uncached_input = max(0, total_input - cached)
    output = usage.completion_tokens or 0

    cache_rate = (
        pricing.cache_read_per_million
        if pricing.cache_read_per_million is not None
        else pricing.input_per_million
    )
    cost_usd = (
        (uncached_input / 1_000_000.0) * pricing.input_per_million
        + (cached / 1_000_000.0) * cache_rate
        + (output / 1_000_000.0) * pricing.output_per_million
    )
    return round(cost_usd, 6)


@dataclass(frozen=True, slots=True)
class UsageReport:
    """Combined view separating reported provider metrics from local estimates."""

    reported_usage: Usage
    estimated_cost_usd: float | None
    total_elapsed_seconds: float
    total_model_seconds: float
    total_tool_seconds: float
    turns: int
    tool_calls: int
    message_count: int
