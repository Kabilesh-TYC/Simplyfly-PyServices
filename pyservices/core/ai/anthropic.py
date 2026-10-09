"""``AnthropicProvider`` (PRD API §23.6): ``messages.create`` with ``temperature=0`` and ``max_tokens=2000``.

The SDK client is built with ``max_retries=0``: a paid call is never repeated automatically (B11, B42).
"""

from typing import Any

from pyservices.core.ai.base import MAX_OUTPUT_TOKENS, AiResult, InvalidAiResponse, json_object, system_prompt


class AnthropicProvider:
    def __init__(self, api_key: str, client: Any = None) -> None:
        if client is None:
            import anthropic

            client = anthropic.Anthropic(api_key=api_key, max_retries=0)
        self._client = client

    def parse(self, masked_text: str, schema: dict[str, Any], model: str, timeout: int) -> AiResult:
        response = self._client.messages.create(
            model=model,
            max_tokens=MAX_OUTPUT_TOKENS,
            temperature=0,
            system=system_prompt(schema),
            messages=[{"role": "user", "content": masked_text}],
            timeout=timeout,
        )
        usage = response.usage
        cached = getattr(usage, "cache_read_input_tokens", None) or 0
        written = getattr(usage, "cache_creation_input_tokens", None) or 0
        text = "".join(block.text for block in response.content if getattr(block, "type", None) == "text")
        result = AiResult(
            data={},
            input_tokens=usage.input_tokens + cached + written,  # Anthropic counts cache reads and writes apart
            cached_input_tokens=cached,
            output_tokens=usage.output_tokens,
        )
        data = json_object(text)
        if data is None:
            raise InvalidAiResponse(result)
        return AiResult(data, result.input_tokens, result.cached_input_tokens, result.output_tokens)
