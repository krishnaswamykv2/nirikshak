"""python -m pytest -q tests/"""
import copy
import json
from pathlib import Path

import pytest

from nirikshak import data_source as ds
from nirikshak import sample_data as sd
from nirikshak.report.render import SECTIONS, check_pdf, render_8d_pdf, validate

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "nirikshak" / "report" / "samples" / "lot47_8d.json"


def test_sample_pdf_renders_every_section(tmp_path):
    pdf = render_8d_pdf(SAMPLE, tmp_path / "8d.pdf")
    res = check_pdf(pdf)
    assert all(res["sections"].values()), res["sections"]
    assert res["annex"]
    assert res["images"] == 4          # drift chart + 3 heatmaps


def test_sample_evidence_matches_ledger():
    rep = json.loads(SAMPLE.read_text())
    df = sd.make_shift().set_index("part_id")
    for p in rep["evidence"]["parts"]:
        assert df.loc[p["part_id"], "ts"] == p["ts"]
        assert df.loc[p["part_id"], "score"] == p["score"]
    for c in rep["evidence"]["containment_list"]:
        assert c["part_id"] in df.index


def test_validate_rejects_missing_section():
    rep = json.loads(SAMPLE.read_text())
    bad = copy.deepcopy(rep)
    del bad["D4_root_cause"]
    with pytest.raises(ValueError, match="D4_root_cause"):
        validate(bad)
    assert len(SECTIONS) == 8


def test_verify_detects_tampering():
    df = sd.chain(sd.make_shift())
    assert sd.verify(df)[0]
    df.loc[100, "score"] = 0.10       # edit a row after the fact
    ok, n, bad = sd.verify(df)
    assert not ok and bad == df.loc[100, "part_id"]


def test_investigate_returns_pdf():
    inv = ds.investigate("Lot 47: 3 cracked parts")
    assert inv.lot_id == "L47"
    assert inv.pdf_path.read_bytes()[:5] == b"%PDF-"


def test_app_flow():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not at.exception
    {b.label: b for b in at.button}["Verify ledger"].click().run()
    assert "Chain intact" in at.success[0].value
    {b.label: b for b in at.button}["Investigate"].click().run()
    assert not at.exception
    assert len(at.get("download_button")) == 1
