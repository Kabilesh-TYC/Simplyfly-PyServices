"""Display masks (PRD database §10.5, B21)."""

from pyservices.core.masking import (
    mask_account_number,
    mask_email,
    mask_ifsc,
    mask_name,
    mask_phone,
    mask_token,
)


def test_mask_email_without_at_shows_nothing():
    assert mask_email("9876543210") == "••••"
    assert mask_email("ops@example.org") == "o•••@example.org"


def test_mask_account_number_of_the_normalised_value_and_under_8_characters():
    assert mask_account_number("12345") == "••••"
    assert mask_account_number("1234567") == "••••"
    assert mask_account_number("12345678") == "••••5678"
    assert mask_account_number("1234 567-") == "••••"  # 7 characters once normalised
    assert mask_account_number("0012 3456-ab") == "••••56AB"


def test_other_masks_unchanged():
    assert mask_ifsc("SBIN0001234") == "SBIN0••••••"
    assert mask_name("Ravi Kumar") == "R•••• K••••"
    assert mask_phone("+91 98765 43210") == "••••10"
    assert mask_token("anything") == "••••"
