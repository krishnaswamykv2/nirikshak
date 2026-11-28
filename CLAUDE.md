# Nirikshak — AI Quality Engineer for MSME Suppliers

Hackathon project for BUILD 2036 (TiE Global Summit 2026, Frontier 04: Manufacturing Renaissance).
Submission deadline: Monday 30 Nov 2026. Aim to submit by 14:00 IST.

## Product in one line
An offline AI quality engineer for auto-component MSMEs: it inspects every part, keeps tamper-evident
evidence, warns before defects start, and turns an OEM complaint into an evidence-backed 8D report in minutes.

## The demo story (everything we build serves this)
1. A simulated shift runs: parts are inspected, verdicts and scores go into the ledger.
2. The process slowly drifts; the drift engine alerts before rejects start.
3. An OEM complaint arrives: "Lot 47: 3 screws with damaged threads" (MVTec screw has no crack class).
4. Click Investigate: agents trace the lot, find the drift window and leading sensor signal,
   list parts to quarantine, and produce a D1–D8 8D report as a PDF.
5. `verify_chain()` proves the evidence was not edited.

## Four layers
1. See — anomaly model trained on good parts only (Anomalib EfficientAD or PatchCore), score + heatmap.
2. Remember — Quality Ledger in SQLite, every row SHA-256 hash-chained to the previous row.
3. Understand — drift engine: rolling trend of PASS scores + correlation with vibration/current/temp.
4. Respond — agents (trace, root-cause, containment, report) on a local LLM via Ollama (Gemma).

## Hard rules
- Priority order: P0 before P1 before P2. No hardware work (P2) until the full P0 story runs end to end.
  - P0: anomaly model, ledger + verify_chain, shift simulator, drift engine, agents → 8D PDF, Streamlit dashboard.
  - P1: INT8 export + Raspberry Pi benchmarks, Teach Mode (new recipe from ~20 good images).
  - P2: physical station (camera, IR trigger, LEDs, Arduino reject servo), real sensors.
- Fully offline: LLM is Gemma via Ollama only. No cloud LLM APIs.
- The LLM never computes facts. SQL queries, statistics and drift detection are plain Python tools;
  the LLM only orchestrates and writes explanation text. Force JSON output from the LLM and validate it.
- Every change must be run and shown working (run the script or a test) before it is considered done.
- Commit after every working block with a clear message.
- Report only measured numbers. Never invent benchmark results.

## Environment
- Windows 11, Python 3.11, NVIDIA RTX 4060 Laptop GPU (8 GB) for training.
- Edge target: Raspberry Pi 4B (ONNX / OpenVINO INT8).
- Dataset: MVTec AD (screw, metal nut) in data/ — licence is non-commercial (CC BY-NC-SA); note this in README.

## Repo structure
```
nirikshak/
├── CLAUDE.md
├── README.md
├── requirements.txt
├── data/                  # MVTec AD subset, sample past 8Ds (gitignored if large)
├── models/                # trained + INT8 models, one per recipe
├── nirikshak/
│   ├── inspect/           # train.py, infer.py, teach.py, export_int8.py
│   ├── ledger/            # db.py, hashchain.py (append_part, verify_chain)
│   ├── simulate/          # shift.py: image replay + injected drift + sensor logs
│   ├── drift/             # engine.py: rolling trend, alerts, leading-signal detection
│   ├── agents/            # trace.py, root_cause.py, containment.py, report.py, graph.py
│   └── report/            # 8D PDF template + renderer
├── hw/                    # pi_station.py, arduino_reject.ino (P2)
├── app.py                 # Streamlit dashboard
└── bench/                 # benchmark scripts + results.csv
```

## Ledger schema
Table `parts`:
| column | type | meaning |
|---|---|---|
| part_id | TEXT | unique, e.g. L47-0213 |
| lot_id | TEXT | e.g. L47 |
| recipe | TEXT | part type / model used |
| ts | TEXT | ISO timestamp |
| shift | TEXT | A, B or C |
| image_sha256 | TEXT | hash of captured image |
| image_path | TEXT | captured (or, in simulation, replayed source) image file |
| score | REAL | anomaly score |
| verdict | TEXT | PASS or REJECT |
| heatmap_path | TEXT | saved heatmap image |
| vib_rms | REAL | vibration RMS at capture |
| current_a | REAL | motor current at capture |
| temp_c | REAL | motor temperature at capture |
| prev_hash | TEXT | row_hash of previous row ("GENESIS" for first) |
| row_hash | TEXT | SHA-256 of this row's fields (canonical JSON) + prev_hash |

`parts` rows never change after insert. Operator labels arrive later, so they live in their own table.

Table `labels` (append-only, its own hash chain, same hashing rule as `parts`):
| column | type | meaning |
|---|---|---|
| part_id | TEXT | references parts.part_id |
| ts | TEXT | ISO timestamp of the label |
| label | TEXT | "real_defect" or "false_alarm" |
| labelled_by | TEXT | operator name or ID |
| prev_hash | TEXT | row_hash of previous label row ("GENESIS" for first) |
| row_hash | TEXT | SHA-256 of this row's fields (canonical JSON) + prev_hash |

A part's current label is its most recent `labels` row; a correction is a new row, never an UPDATE.
`verify_chain()` checks both the `parts` and the `labels` chains.

Other tables:
- `alerts` (alert_id, ts, lot_id, window_start, window_end, leading_signal, description)
- `complaints` (complaint_id, ts, text, lot_id, status)
- `reports_8d` (report_id, complaint_id, json, pdf_path, signed_by, signed_at)

## 8D report sections
D1 Team · D2 Problem description · D3 Interim containment · D4 Root cause ·
D5 Permanent corrective action · D6 Implementation and validation · D7 Prevent recurrence · D8 Closure.
Every claim in the report must point to ledger evidence (part IDs, timestamps, charts, heatmaps).
A human signs off; the system never sends anything to the OEM by itself.
