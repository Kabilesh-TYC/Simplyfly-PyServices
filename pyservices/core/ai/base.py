"""The AI provider interface (PRD API §23.6): ``AiProvider.parse`` and its ``AiResult``, the fixed system prompt, and
the errors that end an AI step without a call.

Nothing here logs, and no exception carries the prompt, the masked text, the response or a key.
"""

import json
from dataclasses import dataclass
from typing import Any, Protocol

PROMPT_VERSION = "1"
MAX_OUTPUT_TOKENS = 2000  # Anthropic: max_tokens


@dataclass(frozen=True)
class AiResult:
    """The provider's JSON answer and its token counts. ``input_tokens`` counts every input token, cached ones
    included (``cached_input_tokens`` is the part read from the cache; §23.6 cost formula)."""

    data: dict[str, Any]
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int


class AiProvider(Protocol):
    def parse(self, masked_text: str, schema: dict[str, Any], model: str, timeout: int) -> AiResult: ...


class AiError(Exception):
    """Base of the AI step's own errors; the class name is what ``core_ai_calls.error`` stores."""


class MissingApiKey(AiError):
    """B42: the configured provider's API key is not set (no call)."""


class NoPriceForModel(AiError):
    """B42: ``ai.model`` has no entry in ``ai.prices``, so the budget cannot be enforced (no call)."""


class InvalidAiResponse(AiError):
    """The provider answered, but not with one JSON object. ``usage`` keeps the tokens paid for (the text is never
    kept)."""

    def __init__(self, usage: AiResult) -> None:
        super().__init__("the AI response is not a JSON object")
        self.usage = usage


def system_prompt(schema: dict[str, Any]) -> str:
    """The fixed system prompt (``PROMPT_VERSION`` 1): the questions with their keys and the JSON shape to return, from
    ``schema`` (``{"questions": [{"number", "key", "label"}], "answerKeys": {...}, "contactCategories": [...],
    "bankPurposes": [...]}``, built by the caller from its questionnaire)."""
    questions = "\n".join(f"{q['number']} [{q['key']}] {q['label']}" for q in schema["questions"])
    return (
        "You read an email reply to a questionnaire and return its answers as one JSON object.\n"
        "Use only text present in the message; never guess or invent a value. Leave out what the message does not "
        "answer. Values written as [[KIND_n]] are placeholders: copy them exactly as they appear.\n\n"
        f"The questions:\n{questions}\n\n"
        "Return exactly this JSON shape and nothing else:\n"
        '{"answers": {<answer key>: true|false|string|null}, '
        '"contacts": {<category>: [{"organizationName", "contactPerson", "email", "phone"}]}, '
        '"bankAccounts": [{"purpose", "position", "accountHolder", "bankBranch", "accountNumber", "ifsc", '
        '"billingEmail", "feeDescription"}]}\n'
        f"Answer keys (yes/no unless marked text): {json.dumps(schema['answerKeys'])}\n"
        f"Contact categories: {json.dumps(schema['contactCategories'])}\n"
        f"Bank purposes (position = the account's order, from 1): {json.dumps(schema['bankPurposes'])}"
    )


def json_object(text: str) -> dict[str, Any] | None:
    """The JSON object in ``text`` (the whole text, or from its first ``{`` to its last ``}``), else None."""
    for candidate in (text, text[text.find("{") : text.rfind("}") + 1] if "{" in text else ""):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None
