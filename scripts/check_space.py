"""Smoke-test a built hf_space/ the way the Space runs it. Run from inside hf_space/, in a venv
that has only hf_space/requirements.txt installed:

    cd hf_space && <venv>/python ../scripts/check_space.py

Loads all five dashboard pages with Streamlit's AppTest, clicks Investigate on the default complaint,
and fails if any page raises, if the code is not the hf_space copy, or if anything opens a URL
(no Ollama / LLM call in replay mode). Works on a temp copy of demo/ledger.db; the bundle is not changed.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True        # keep hf_space/ clean for upload
HERE = Path.cwd()
sys.path.insert(0, str(HERE))
PAGES = ["views/overview.py", "views/live.py", "views/drift.py", "views/complaints.py", "views/ledger.py"]

calls: list[str] = []


def _no_network(req, *a, **k):
    calls.append(getattr(req, "full_url", str(req)))
    raise OSError("network disabled by check_space.py")


def _footer(at) -> bool:
    """MVTec AD attribution + CC BY-NC-SA 4.0 note rendered on this run."""
    md = " ".join(str(getattr(e, "value", "")) for e in at.get("html")) + " ".join(m.value for m in at.markdown)
    return "MVTec AD" in md and "CC BY-NC-SA 4.0" in md


def main() -> int:
    if not (HERE / "app.py").exists() or not (HERE / "demo" / "ledger.db").exists():
        print("Run from inside hf_space/ (app.py and demo/ledger.db must be here).")
        return 2
    tmp = Path(tempfile.mkdtemp())
    shutil.copyfile(HERE / "demo" / "ledger.db", tmp / "ledger.db")
    os.environ.update(NIRIKSHAK_DEMO_REPLAY="1", NIRIKSHAK_DB=str(tmp / "ledger.db"), MPLBACKEND="Agg")
    urllib.request.urlopen = _no_network

    import nirikshak
    from streamlit.testing.v1 import AppTest
    assert Path(nirikshak.__file__).resolve().is_relative_to(HERE), nirikshak.__file__
    for mod in ("torch", "anomalib", "sklearn", "openvino"):
        assert mod not in sys.modules, f"{mod} was imported"

    failed = 0
    for page in PAGES:
        at = AppTest.from_file(str(HERE / "app.py"), default_timeout=120)
        at.run()
        if page != PAGES[0]:
            at.switch_page(page).run()
        extra = ""
        has_footer = _footer(at)
        if page == "views/complaints.py" and not at.exception:
            at.button(key="investigate").click().run()
            notes = [c.value for c in at.caption]
            note = next((n for n in notes if "Facts from the ledger" in n), None)
            pdfs = list(tmp.glob("8D_*.pdf"))
            ok = note is not None and "NIRIKSHAK_DEMO_REPLAY=1" in note and pdfs
            extra = f"  investigate -> {pdfs[0].name if pdfs else 'NO PDF'}; note: {note}"
            failed += not ok
            has_footer = has_footer and _footer(at)
        bad = bool(at.exception) or not has_footer
        failed += bad
        print(f"{'FAIL' if bad else 'ok  '} {page:<22} exceptions={len(at.exception)} footer={has_footer}")
        for e in at.exception:
            print("   ", e.message)
        if extra:
            print(extra)

    for mod in ("torch", "anomalib", "sklearn", "openvino"):
        if mod in sys.modules:
            print(f"FAIL {mod} was imported")
            failed += 1
    print(f"URLs opened: {calls or 'none'}")
    failed += bool(calls)
    print("ALL PAGES OK" if not failed else f"{failed} check(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
