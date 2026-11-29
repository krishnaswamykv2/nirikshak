"""Smoke-test a built streamlit_demo/ the way Streamlit Community Cloud runs it. Use a venv that has only
streamlit_demo/requirements.txt installed:

    <venv>/python scripts/check_demo.py [streamlit_demo]

Copies the folder to a temp dir (Investigate writes to the ledger; the bundle is not changed), clears
NIRIKSHAK_DEMO_REPLAY / NIRIKSHAK_DB (no secrets on the host), then with Streamlit's AppTest loads all seven
pages (Supplier and OEM sections) and clicks Investigate. Fails if a page raises, the licence footer is missing, replay mode or the
bundled ledger did not switch on by themselves, the code is not the bundle's copy, a heavy package
(torch, anomalib, sklearn, openvino) is imported, or anything opens a URL (no Ollama / LLM call).
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
PAGES = ["views/overview.py", "views/live.py", "views/drift.py", "views/complaints.py", "views/ledger.py",
         "views/oem.py", "views/patterns.py"]
HEAVY = ("torch", "anomalib", "sklearn", "openvino")

calls: list[str] = []


def _no_network(req, *a, **k):
    calls.append(getattr(req, "full_url", str(req)))
    raise OSError("network disabled by check_demo.py")


def _footer(at) -> bool:
    """MVTec AD attribution + CC BY-NC-SA 4.0 note rendered on this run."""
    md = " ".join(str(getattr(e, "value", "")) for e in at.get("html")) + " ".join(m.value for m in at.markdown)
    return "MVTec AD" in md and "CC BY-NC-SA 4.0" in md


def main() -> int:
    src = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "streamlit_demo")
    if not (src / "app.py").exists() or not (src / "demo" / "ledger.db").exists():
        print(f"{src} is not a built demo folder (app.py and demo/ledger.db must be there).")
        return 2
    here = Path(tempfile.mkdtemp()) / "app"
    shutil.copytree(src, here, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    for k in ("NIRIKSHAK_DEMO_REPLAY", "NIRIKSHAK_DB", "OLLAMA_HOST", "NIRIKSHAK_LLM", "NIRIKSHAK_SUPPLIERS_DIR",
              "NIRIKSHAK_SUPPLIER"):
        os.environ.pop(k, None)
    os.environ["MPLBACKEND"] = "Agg"
    os.chdir(here)
    sys.path.insert(0, str(here))
    urllib.request.urlopen = _no_network

    import nirikshak
    from streamlit.testing.v1 import AppTest
    assert Path(nirikshak.__file__).resolve().is_relative_to(here.resolve()), nirikshak.__file__

    failed = 0
    for i, page in enumerate(PAGES):
        at = AppTest.from_file(str(here / "app.py"), default_timeout=120)
        at.run()
        if i == 0:      # app.py set the defaults itself (env was cleared above)
            auto = (os.environ.get("NIRIKSHAK_DEMO_REPLAY") == "1"
                    and Path(os.environ.get("NIRIKSHAK_DB", "")).resolve() == (here / "demo" / "ledger.db").resolve())
            print(f"{'ok  ' if auto else 'FAIL'} auto replay: NIRIKSHAK_DEMO_REPLAY={os.environ.get('NIRIKSHAK_DEMO_REPLAY')} "
                  f"NIRIKSHAK_DB={os.environ.get('NIRIKSHAK_DB')}")
            failed += not auto
        if page != PAGES[0]:
            at.switch_page(page).run()
        extra = ""
        has_footer = _footer(at)
        if page == "views/complaints.py" and not at.exception:
            at.button(key="investigate").click().run()
            notes = [c.value for c in at.caption]
            note = next((n for n in notes if "Facts from the ledger" in n), None)
            pdfs = list((here / "demo").glob("8D_*.pdf"))
            ok = note is not None and "NIRIKSHAK_DEMO_REPLAY=1" in note and bool(pdfs)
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

    for mod in HEAVY:
        if mod in sys.modules:
            print(f"FAIL {mod} was imported")
            failed += 1
    print(f"URLs opened: {calls or 'none'}")
    failed += bool(calls)
    print("ALL PAGES OK" if not failed else f"{failed} check(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
