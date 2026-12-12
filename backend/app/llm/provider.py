"""LLM access behind one interface, always with typed structured output.

Agents ask for a Pydantic model and get either a validated instance or an `LLMUnavailable`
error, in which case they fall back to their deterministic path. Swapping providers means
writing one class; agents never import a vendor SDK.
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(Exception):
    """No provider configured, or the provider failed after retries."""


@dataclass
class LLMResult[T: BaseModel]:
    value: T
    model: str
    tokens_in: int = 0
    tokens_out: int = 0


class LLMProvider(Protocol):
    name: str

    async def structured(
        self, *, system: str, user: str, schema: type[T], temperature: float = 0.2
    ) -> LLMResult[T]: ...


class DisabledProvider:
    name = "disabled"

    async def structured(
        self, *, system: str, user: str, schema: type[T], temperature: float = 0.2
    ) -> LLMResult[T]:
        raise LLMUnavailable("No LLM provider configured (set OPENAI_API_KEY)")


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, model: str, timeout: float, max_retries: int) -> None:
        from openai import AsyncOpenAI

        self.model = model
        self.client = AsyncOpenAI(api_key=api_key, timeout=timeout, max_retries=max_retries)

    async def structured(
        self, *, system: str, user: str, schema: type[T], temperature: float = 0.2
    ) -> LLMResult[T]:
        import openai

        try:
            response = await self.client.responses.parse(
                model=self.model,
                input=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                text_format=schema,
                temperature=temperature,
            )
        except openai.OpenAIError as exc:
            log.warning("llm.call_failed", provider=self.name, error=type(exc).__name__)
            raise LLMUnavailable(f"OpenAI call failed: {type(exc).__name__}") from exc
        parsed = response.output_parsed
        if parsed is None:
            raise LLMUnavailable("OpenAI returned no parsable output (refusal or empty)")
        usage = response.usage
        return LLMResult(
            value=parsed,
            model=self.model,
            tokens_in=getattr(usage, "input_tokens", 0) or 0,
            tokens_out=getattr(usage, "output_tokens", 0) or 0,
        )


class FakeProvider:
    """Test double: returns whatever the handler for the requested schema builds."""

    name = "fake"

    def __init__(self, handlers: dict[type[BaseModel], Callable[[str], Any]]) -> None:
        self.handlers = handlers
        self.calls: list[tuple[str, str]] = []

    async def structured(
        self, *, system: str, user: str, schema: type[T], temperature: float = 0.2
    ) -> LLMResult[T]:
        self.calls.append((schema.__name__, user))
        handler = self.handlers.get(schema)
        if handler is None:
            raise LLMUnavailable(f"FakeProvider has no handler for {schema.__name__}")
        value = handler(user)
        return LLMResult(value=schema.model_validate(value), model="fake")


@lru_cache
def get_llm() -> LLMProvider:
    settings = get_settings()
    key = settings.openai_api_key.get_secret_value()
    if not key:
        return DisabledProvider()
    return OpenAIProvider(key, settings.openai_model, settings.llm_timeout_seconds,
                          settings.llm_max_retries)
