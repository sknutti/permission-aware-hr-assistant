"""`hr-synth render` end to end against a fake Bedrock: files, metadata, labels, resume."""

import json
from typing import TYPE_CHECKING

from hr_synth.bedrock import RenderedText
from hr_synth.cli import render_corpus
from hr_synth.testing import FakeBedrock

if TYPE_CHECKING:
    from pathlib import Path

REPLY = RenderedText(text="Synthetic body text.", fact_ids_used=["x"]).model_dump_json()
DOC_TYPES = 5


def test_sample_render_writes_docs_metadata_and_labels(tmp_path: Path) -> None:
    client = FakeBedrock([REPLY] * DOC_TYPES)

    status = render_corpus(42, tmp_path, sample=True, force=False, client=client)

    assert status == 0
    docs = sorted((tmp_path / "docs").glob("*.md"))
    assert len(docs) == DOC_TYPES
    labels = json.loads((tmp_path / "labels.json").read_text())
    assert [row["doc_id"] for row in labels] == sorted(d.stem for d in docs)
    for doc, row in zip(docs, labels, strict=True):
        text = doc.read_text()
        assert text.startswith("# ")
        assert f"Reference: {row['canary']}" in text
        assert "Synthetic body text." in text
        meta = json.loads(doc.with_name(doc.name + ".metadata.json").read_text())
        attrs = meta["metadataAttributes"]
        assert attrs["doc_id"] == doc.stem
        assert set(attrs) == {
            "doc_id",
            "subject_employee_id",
            "author_id",
            "doc_type",
            "visibility",
            "org_unit",
        }
        assert "canary" not in json.dumps(meta).lower()  # ground truth stays out of the index
    assert (tmp_path / "org.json").exists()
    assert (tmp_path / "facts.json").exists()


def test_rerun_skips_docs_already_on_disk(tmp_path: Path) -> None:
    render_corpus(42, tmp_path, sample=True, force=False, client=FakeBedrock([REPLY] * DOC_TYPES))
    again = FakeBedrock([])  # any call would exhaust the script and fail

    assert render_corpus(42, tmp_path, sample=True, force=False, client=again) == 0
    assert again.calls == []
    assert len(json.loads((tmp_path / "labels.json").read_text())) == DOC_TYPES


def test_failed_docs_are_reported_and_not_written(tmp_path: Path) -> None:
    client = FakeBedrock([REPLY] * (DOC_TYPES - 1) + ["not json"])

    assert render_corpus(42, tmp_path, sample=True, force=False, client=client) == 1
    assert len(list((tmp_path / "docs").glob("*.md"))) == DOC_TYPES - 1
