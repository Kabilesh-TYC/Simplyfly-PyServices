import pytest

from pyservices.core.addressing import MAX_LOCAL_PART, plus_address


def test_plus_address():
    token = "0123456789abcdef0123"
    assert plus_address("postsmtp23@gmail.com", f"onb-{token}") == f"postsmtp23+onb-{token}@gmail.com"


@pytest.mark.parametrize("base", ["postsmtp23.gmail.com", "a@b@gmail.com", "@gmail.com", "postsmtp23@"])
def test_plus_address_rejects_bad_base(base):
    with pytest.raises(ValueError):
        plus_address(base, "onb-abc")


def test_plus_address_local_part_limit():
    local = "a" * (MAX_LOCAL_PART - len("+onb-") - 3)
    assert plus_address(f"{local}@gmail.com", "onb-abc") == f"{local}+onb-abc@gmail.com"  # exactly 64
    with pytest.raises(ValueError, match="64"):
        plus_address(f"{local}@gmail.com", "onb-abcd")  # 65


@pytest.mark.parametrize("tag", ["", "a b", "a@b", "a+b"])
def test_plus_address_rejects_bad_tag(tag):
    with pytest.raises(ValueError):
        plus_address("postsmtp23@gmail.com", tag)
