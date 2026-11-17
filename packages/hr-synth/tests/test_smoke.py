import pytest

from hr_synth import main


def test_main_runs(capsys: pytest.CaptureFixture[str]) -> None:
    main()
    assert "hr-synth" in capsys.readouterr().out
