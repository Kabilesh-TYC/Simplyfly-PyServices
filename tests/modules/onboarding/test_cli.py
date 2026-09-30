import pytest

from pyservices.modules.onboarding import cli
from pyservices.modules.onboarding.samples import SAMPLE
from pyservices.modules.onboarding.settings import OnboardingSettings


def test_render_writes_both_variants_with_sizes(tmp_path, capsys):
    code = cli.main(
        ["render", "--variant", "all", "--out", str(tmp_path), "--airport-name", "Test Airport", "--icao", "vabb"],
        onboarding_settings=OnboardingSettings(_env_file=None),
    )
    assert code == 0
    out = capsys.readouterr().out
    for variant in ("link", "form"):
        path = tmp_path / f"onboarding_{variant}.html"
        html = path.read_text(encoding="utf-8")
        assert "Test Airport (VABB)" in html
        assert SAMPLE["form_url"] in html
        assert f"wrote {path} (" in out and "KB)" in out


def test_cli_has_no_send_command(capsys):
    # Test sends moved to the dev-only API endpoint.
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["send", "--variant", "link", "--to", "a@example.com"])
    assert "invalid choice: 'send'" in capsys.readouterr().err
