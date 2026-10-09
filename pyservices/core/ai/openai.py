"""``OpenAiProvider`` (PRD API §23.6): ``chat.completions.create`` with ``response_format={"type": "json_object"}``
and ``temperature=0``.

The SDK client is built with ``max_retries=0``: a paid call is never repeated automatically (B11, B42).
"""

from typing import Any

from pyservices.core.ai.base import AiResult, InvalidAiResponse, json_object, system_prompt


class OpenAiProvider:
    def __init__(self, api_key: str, client: Any = None) -> None:
        if client is None:
            import openai

            client = openai.OpenAI(api_key=api_key, max_retries=0)
        self._client = client

    def parse(self, masked_text: str, schema: dict[str, Any], model: str, timeout: int) -> AiResult:
        response = self._client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt(schema)},
                {"role": "user", "content": masked_text},
            ],
            response_format={"type": "json_object"},
            temperature=0,
            timeout=timeout,
        )
        usage = response.usage
        details = getattr(usage, "prompt_tokens_details", None)
        result = AiResult(
            data={},
            input_tokens=usage.prompt_tokens,  # cached tokens included
            cached_input_tokens=(getattr(details, "cached_tokens", None) or 0) if details is not None else 0,
            output_tokens=usage.completion_tokens,
        )
        data = json_object(response.choices[0].message.content or "") if response.choices else None
        if data is None:
            raise InvalidAiResponse(result)
        return AiResult(data, result.input_tokens, result.cached_input_tokens, result.output_tokens)
