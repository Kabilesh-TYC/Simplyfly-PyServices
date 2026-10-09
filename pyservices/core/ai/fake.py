"""``FakeAiProvider`` (PRD API §23.6, tests and development): answers from a callable or a fixed dict, records what it
received (the masked text only ever reaches it), and makes no network call."""

from collections.abc import Callable
from typing import Any

from pyservices.core.ai.base import AiResult


class FakeAiProvider:
    """``answer`` = the data to return, or a function of the masked text returning it; ``error`` = an exception to
    raise instead. ``calls`` holds ``(masked_text, schema, model, timeout)`` of every call."""

    def __init__(
        self,
        answer: dict[str, Any] | Callable[[str], dict[str, Any]] | None = None,
        *,
        input_tokens: int = 1000,
        cached_input_tokens: int = 0,
        output_tokens: int = 200,
        error: Exception | None = None,
    ) -> None:
        self.answer = answer if answer is not None else {}
        self.input_tokens = input_tokens
        self.cached_input_tokens = cached_input_tokens
        self.output_tokens = output_tokens
        self.error = error
        self.calls: list[tuple[str, dict[str, Any], str, int]] = []

    def parse(self, masked_text: str, schema: dict[str, Any], model: str, timeout: int) -> AiResult:
        self.calls.append((masked_text, schema, model, timeout))
        if self.error is not None:
            raise self.error
        data = self.answer(masked_text) if callable(self.answer) else self.answer
        return AiResult(dict(data), self.input_tokens, self.cached_input_tokens, self.output_tokens)
