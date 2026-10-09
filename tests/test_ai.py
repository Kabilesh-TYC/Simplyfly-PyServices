"""AI fallback pieces without a database (PRD API §23.6, B17, B42): masking in order, unmasking and leftover
placeholders, the cost formula, the prompt, and the Anthropic / OpenAI adapters with a mocked SDK client (no real key,
no network)."""

import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr

from pyservices.core import ai
from pyservices.core.ai.anthropic import AnthropicProvider
from pyservices.core.ai.base import MAX_OUTPUT_TOKENS, PROMPT_VERSION, AiResult, InvalidAiResponse, MissingApiKey
from pyservices.core.ai.fake import FakeAiProvider
from pyservices.core.ai.masking import Masker, has_placeholder
from pyservices.core.ai.openai import OpenAiProvider
from pyservices.core.config import Settings
from pyservices.modules.onboarding.jobs.parsing import AI_SCHEMA

# --- Masking (§23.6, in this order) -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("mail ops@example.com now", "mail [[EMAIL_1]] now"),
        ("IFSC sbin0001234 here", "IFSC [[IFSC_1]] here"),
        ("call +91 98765 43210 today", "call [[PHONE_1]] today"),
        ("ref AB12CD3456 ok", "ref [[ACCT_1]] ok"),  # B17: letters and digits, at least 4 digits
        ("account 1234 5678 9012 3456 ok", "account [[NUM_1]] ok"),  # B17: grouped by spaces
        ("number 1234-567 ok", "number [[NUM_1]] ok"),  # B17: a 7-digit number, grouped by a hyphen
        ("number 1234567 ok", "number [[ACCT_1]] ok"),  # 7 digits as one token: the letter-and-digit rule first
        ("short 12345 stays", "short 12345 stays"),
        ("tel 044 1234 5678", "tel [[NUM_1]]"),  # a phone without "+" is a number of 6+ digits
    ],
)
def test_each_masking_rule(text: str, masked: str) -> None:
    assert Masker().mask(text) == masked


def test_rules_apply_in_order() -> None:
    """Emails first (their digits are never an account), then IFSC, phones with "+", tokens, numbers."""
    masker = Masker()
    text = "pay12345678@example.com, SBIN0001234, +91 98765 43210, AB12CD3456, 0012 3456 7890"
    assert masker.mask(text) == "[[EMAIL_1]], [[IFSC_1]], [[PHONE_1]], [[ACCT_1]], [[NUM_1]]"
    assert masker.count == 5


def test_same_value_same_placeholder() -> None:
    masker = Masker()
    masked = masker.mask("a@example.com b@example.com a@example.com 123456789 123456789")
    assert masked == "[[EMAIL_1]] [[EMAIL_2]] [[EMAIL_1]] [[ACCT_1]] [[ACCT_1]]"
    assert masker.count == 3


def test_unmask_round_trip_and_leftovers() -> None:
    masker = Masker()
    masked = masker.mask("Holder: Test Authority, account 0012 3456 7890, IFSC ABCD0123456, billing@example.com")
    data = {
        "bankAccounts": [{"accountNumber": "[[NUM_1]]", "ifsc": "[[IFSC_1]]", "billingEmail": "[[EMAIL_1]]"}],
        "contacts": {"aocc": [{"email": "[[EMAIL_7]]"}]},  # a placeholder the text never had
    }
    assert "0012" not in masked and "ABCD0123456" not in masked and "billing@" not in masked
    unmasked = masker.unmask(data)
    assert unmasked["bankAccounts"][0] == {
        "accountNumber": "0012 3456 7890",
        "ifsc": "ABCD0123456",
        "billingEmail": "billing@example.com",
    }
    assert unmasked["contacts"]["aocc"][0]["email"] == "[[EMAIL_7]]"
    assert has_placeholder(unmasked["contacts"]) and not has_placeholder(unmasked["bankAccounts"])


# --- Cost (§23.6) ---------------------------------------------------------------------------------------------------


def test_cost_formula() -> None:
    price = {"input": 1.0, "output": 5.0, "cachedInput": 0.1}
    result = AiResult({}, input_tokens=1200, cached_input_tokens=200, output_tokens=300)
    # ((1200 - 200) × 1.0 + 200 × 0.1 + 300 × 5.0) / 1e6 = 2520 / 1e6
    assert ai.estimated_cost_usd(result, price) == Decimal("0.002520")


# --- The prompt -------------------------------------------------------------------------------------------------------


def test_prompt_lists_the_14_questions_with_their_keys() -> None:
    assert PROMPT_VERSION == "1"
    prompt = ai.base.system_prompt(AI_SCHEMA)
    assert len(AI_SCHEMA["questions"]) == 14
    for question in AI_SCHEMA["questions"]:
        assert f"{question['number']} [{question['key']}] {question['label']}" in prompt
    assert '"bankAccounts"' in prompt and "only text present in the message" in prompt


# --- Provider wiring (B42: no key → no call) ----------------------------------------------------------------------


def test_provider_for_needs_the_key() -> None:
    with pytest.raises(MissingApiKey):
        ai.provider_for("anthropic", Settings(_env_file=None))
    with pytest.raises(MissingApiKey):
        ai.provider_for("openai", Settings(_env_file=None))
    key = SecretStr("test-key-not-real")  # never a real key; the SDK client is built but never called
    assert isinstance(ai.provider_for("anthropic", Settings(_env_file=None, anthropic_api_key=key)), AnthropicProvider)
    assert isinstance(ai.provider_for("openai", Settings(_env_file=None, openai_api_key=key)), OpenAiProvider)


def test_fake_provider_records_what_it_received() -> None:
    fake = FakeAiProvider({"answers": {}})
    assert fake.parse("masked", {"questions": []}, "m", 30).data == {"answers": {}}
    assert fake.calls == [("masked", {"questions": []}, "m", 30)]


# --- Adapters with a mocked SDK client ------------------------------------------------------------------------------

DATA = {"answers": {"ppr_mandatory": True}}


def anthropic_client(text: str) -> MagicMock:
    client = MagicMock()
    client.messages.create.return_value = SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(
            input_tokens=900, cache_read_input_tokens=100, cache_creation_input_tokens=0, output_tokens=50
        ),
    )
    return client


def test_anthropic_adapter() -> None:
    client = anthropic_client(json.dumps(DATA))
    result = AnthropicProvider("unused", client=client).parse("the masked text", AI_SCHEMA, "claude-haiku-4-5", 30)
    assert result == AiResult(DATA, input_tokens=1000, cached_input_tokens=100, output_tokens=50)
    kwargs = client.messages.create.call_args.kwargs
    assert (kwargs["model"], kwargs["temperature"], kwargs["max_tokens"], kwargs["timeout"]) == (
        "claude-haiku-4-5",
        0,
        MAX_OUTPUT_TOKENS,
        30,
    )
    assert kwargs["max_tokens"] == 2000
    assert kwargs["messages"] == [{"role": "user", "content": "the masked text"}]
    assert kwargs["system"] == ai.base.system_prompt(AI_SCHEMA)


def test_anthropic_json_inside_text_and_invalid() -> None:
    wrapped = AnthropicProvider("unused", client=anthropic_client("Here it is:\n" + json.dumps(DATA)))
    assert wrapped.parse("t", AI_SCHEMA, "m", 5).data == DATA
    with pytest.raises(InvalidAiResponse) as raised:
        AnthropicProvider("unused", client=anthropic_client("no json")).parse("t", AI_SCHEMA, "m", 5)
    assert raised.value.usage.output_tokens == 50  # the tokens paid for are kept, the text is not


def openai_client(content: str | None) -> MagicMock:
    client = MagicMock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(
            prompt_tokens=800, completion_tokens=40, prompt_tokens_details=SimpleNamespace(cached_tokens=300)
        ),
    )
    return client


def test_openai_adapter() -> None:
    client = openai_client(json.dumps(DATA))
    result = OpenAiProvider("unused", client=client).parse("the masked text", AI_SCHEMA, "gpt-4o-mini", 45)
    assert result == AiResult(DATA, input_tokens=800, cached_input_tokens=300, output_tokens=40)
    kwargs = client.chat.completions.create.call_args.kwargs
    assert (kwargs["model"], kwargs["temperature"], kwargs["timeout"]) == ("gpt-4o-mini", 0, 45)
    assert kwargs["response_format"] == {"type": "json_object"}
    assert kwargs["messages"] == [
        {"role": "system", "content": ai.base.system_prompt(AI_SCHEMA)},
        {"role": "user", "content": "the masked text"},
    ]
    with pytest.raises(InvalidAiResponse):
        OpenAiProvider("unused", client=openai_client("[1, 2]")).parse("t", AI_SCHEMA, "m", 5)
