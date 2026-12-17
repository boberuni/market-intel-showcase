"""The model behind a small interface, and what its tokens cost.

How it works
------------
* :class:`ModelClient` is a ``Protocol``: anything with an async ``create(...)`` that returns an
  ``anthropic.types.Message`` will do. The real one, :class:`AnthropicModel`, wraps the official
  SDK. The tests pass a fake that returns scripted messages, so the whole harness is tested
  without a key, a network or a bill.
* :class:`ModelSpec` says what differs between the models the eval can run (``--model``): the
  id, the prices, and whether the model takes an ``effort`` setting. Claude Haiku 5.5 (the
  default) thinks by default and runs at effort ``medium``. Claude Haiku 4.5 refuses the effort
  setting, so it is sent nothing: no ``output_config`` and no ``thinking``, which means it runs
  with thinking off.
* :func:`cost_usd` prices one response from its ``usage`` numbers. Prices are per million
  tokens. On Haiku 5.5 a request whose prompt (input + cache writes + cache reads) is over
  100,000 tokens is billed at the higher long-context rate for the whole request; Haiku 4.5 has
  one price at every prompt size.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from anthropic.types import Message, Usage

MODEL = "claude-haiku-5-5"
EFFORT = "medium"  # set explicitly so every run is comparable, even if the default changes


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float


# Haiku 5.5. Prompts up to 100K tokens use the first price, longer prompts the second.
PRICE = Price(input=0.10, output=0.50)
PRICE_LONG = Price(input=0.50, output=2.50)
LONG_PROMPT_TOKENS = 100_000
CACHE_WRITE_FACTOR = 1.25  # writing to the prompt cache costs 1.25x the input price
CACHE_READ_FACTOR = 0.10  # reading from it costs 0.1x


@dataclass(frozen=True)
class ModelSpec:
    """One model the eval can run, and what it costs."""

    id: str
    price: Price
    effort: str | None  # None: the model refuses an effort setting, so none is sent
    price_long: Price | None = None  # None: the same price at every prompt size

    def output_config(self) -> dict[str, Any] | None:
        return None if self.effort is None else {"effort": self.effort}


MODELS: dict[str, ModelSpec] = {
    MODEL: ModelSpec(MODEL, PRICE, EFFORT, PRICE_LONG),
    # Haiku 4.5: $1 / $5 per million tokens, 200K context, no effort setting, no adaptive
    # thinking (thinking would need a fixed budget; it is left off).
    "claude-haiku-4-5": ModelSpec("claude-haiku-4-5", Price(input=1.00, output=5.00), None),
}
DEFAULT_SPEC = MODELS[MODEL]


class ModelClient(Protocol):
    """What the harness needs from a model: one request in, one message out."""

    async def create(
        self,
        *,
        model: str,
        max_tokens: int,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        output_config: dict[str, Any] | None,
    ) -> Message: ...


class AnthropicModel:
    """The real model, through the official SDK. Only built by ``evals.run``, never in tests."""

    def __init__(self, api_key: str) -> None:
        from anthropic import AsyncAnthropic  # imported here: tests never construct a real client

        # The key goes to the client and nowhere else (see evals/secrets.py).
        self._client = AsyncAnthropic(api_key=api_key)

    async def create(
        self,
        *,
        model: str,
        max_tokens: int,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        output_config: dict[str, Any] | None,
    ) -> Message:
        # No temperature, no thinking setting, no forced tool_choice, no prefill: Haiku 5.5
        # thinks by default and those settings are either refused or change its behaviour, and
        # Haiku 4.5 without a thinking setting runs with thinking off.
        params: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "tools": tools,
            "messages": messages,
        }
        if output_config is not None:  # Haiku 4.5 refuses output_config.effort
            params["output_config"] = output_config
        message: Message = await self._client.messages.create(**params)
        return message

    async def close(self) -> None:
        await self._client.close()


@dataclass(frozen=True)
class TokenCount:
    input: int = 0
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0

    @classmethod
    def from_usage(cls, usage: Usage) -> TokenCount:
        return cls(
            input=usage.input_tokens,
            output=usage.output_tokens,
            cache_write=usage.cache_creation_input_tokens or 0,
            cache_read=usage.cache_read_input_tokens or 0,
        )

    def __add__(self, other: TokenCount) -> TokenCount:
        return TokenCount(
            self.input + other.input,
            self.output + other.output,
            self.cache_write + other.cache_write,
            self.cache_read + other.cache_read,
        )


def cost_usd(tokens: TokenCount, spec: ModelSpec = DEFAULT_SPEC) -> float:
    """The price of ONE response (the long-prompt rate depends on that request's prompt size)."""
    prompt = tokens.input + tokens.cache_write + tokens.cache_read
    long = spec.price_long is not None and prompt > LONG_PROMPT_TOKENS
    price = spec.price_long if long and spec.price_long is not None else spec.price
    dollars = (
        tokens.input * price.input
        + tokens.cache_write * price.input * CACHE_WRITE_FACTOR
        + tokens.cache_read * price.input * CACHE_READ_FACTOR
        + tokens.output * price.output
    )
    return dollars / 1_000_000
