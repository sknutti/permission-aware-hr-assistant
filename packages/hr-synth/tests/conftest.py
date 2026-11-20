from typing import cast

import pytest

from hr_synth.testing import FakeBedrock, Step


@pytest.fixture
def fake_client(request: pytest.FixtureRequest) -> FakeBedrock:
    # request.param is Any; cast states what indirect= parametrization sends here.
    return FakeBedrock(cast("list[Step]", request.param))


@pytest.fixture
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    def instant(_attempt: int) -> float:
        return 0.0

    monkeypatch.setattr("hr_synth.render._backoff_s", instant)
