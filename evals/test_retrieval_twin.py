"""The retrieval twin refuses to run on a stale embeddings fixture instead of calling Bedrock."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from retrieval_twin import FIXTURE, StaleFixture, Twin

if TYPE_CHECKING:
    from pathlib import Path


def test_a_fixture_without_a_vector_for_a_chunk_is_stale(tmp_path: Path) -> None:
    stale = tmp_path / "stale.npz"
    with np.load(FIXTURE) as fixture:
        np.savez_compressed(stale, keys=fixture["keys"][1:], vectors=fixture["vectors"][1:])
    with pytest.raises(StaleFixture):
        Twin.build(tmp_path / "db", fixture=stale)
