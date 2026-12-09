"""OpenFGA vs the access oracle. Needs a local OpenFGA server; skipped without one."""

import json
import shutil
import subprocess
from importlib.resources import as_file, files
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from authz.agreement import agreement, summary_agreement
from authz.fga import load, read_model
from authz.testing import SMALL_ORG, every_visibility, without_peer_term
from authz.tuples import tuples
from hr_synth.build import load_acls
from hr_synth.models import Org

if TYPE_CHECKING:
    from openfga_sdk.sync import OpenFgaClient

CORPUS = Path(__file__).parents[3] / "corpus"  # repo data, not package data


def test_small_org_agrees_on_every_pair(fga: OpenFgaClient) -> None:
    acls = every_visibility(SMALL_ORG)
    load(fga, read_model(), tuples(SMALL_ORG, acls), name="test-small")
    result = agreement(fga, SMALL_ORG, acls)
    assert result.disagreements == []
    assert 0 < result.allowed < result.pairs  # some yes, some no: not vacuous
    assert summary_agreement(fga, SMALL_ORG) == []


def test_a_broken_model_is_caught(fga: OpenFgaClient) -> None:
    acls = every_visibility(SMALL_ORG)
    load(fga, without_peer_term(read_model()), tuples(SMALL_ORG, acls), name="test-broken")
    result = agreement(fga, SMALL_ORG, acls)
    assert result.disagreements
    assert {d.visibility for d in result.disagreements} == {"peer_shared"}
    assert all(d.oracle and not d.fga for d in result.disagreements)  # peers lost access


@pytest.mark.skipif(not (CORPUS / "org.json").exists(), reason="corpus not generated")
def test_corpus_agrees_on_every_pair(fga: OpenFgaClient) -> None:
    org = Org.model_validate_json((CORPUS / "org.json").read_text())
    acls = load_acls(CORPUS)
    load(fga, read_model(), tuples(org, acls), name="test-corpus")
    result = agreement(fga, org, acls)
    assert result.pairs == len(org.employees) * len(acls)
    assert result.disagreements == []
    assert summary_agreement(fga, org) == []


@pytest.mark.skipif(shutil.which("fga") is None, reason="fga CLI not installed")
def test_model_json_is_compiled_from_model_fga() -> None:
    with as_file(files("authz").joinpath("model.fga")) as source:
        out = subprocess.run(
            ["fga", "model", "transform", "--file", str(source)],
            capture_output=True,
            text=True,
            check=True,
        )
    assert json.loads(out.stdout) == read_model(), "recompile model.json (see fga.py)"
