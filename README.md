# Nirikshak — offline AI quality engineer for auto-component MSMEs

Small suppliers inspect by sampling, keep paper records, and take days to answer an OEM complaint with an 8D.
Nirikshak inspects every part, keeps a tamper-evident ledger, warns when the process drifts before rejects start,
and drafts an evidence-backed 8D report in minutes, all on a local machine with no cloud services.

> Hackathon prototype (BUILD 2036, TiE Global Summit 2026). The shift is simulated: it replays real PatchCore
> results on MVTec AD screw images; sensor readings and the drift scenario are synthetic.

**Live demo:** <https://nirikshak.streamlit.app> (hosted replay, no LLM; works in Chrome/Opera)
**Video:** TBD

## Architecture

![Nirikshak architecture: edge station, hash-chained Quality Ledger and drift engine, agent layer, dashboard](docs/architecture.png)

Source: [docs/architecture.svg](docs/architecture.svg).

## Real vs simulated

| Layer | Real | Simulated |
|---|---|---|
| Inspection | MVTec AD screw images, PatchCore scores and heatmaps | Sensor readings (vibration, current, temperature) |
| Evidence and drift | Quality Ledger and SHA-256 hash chain, drift engine | Drift scenario (shift timeline, injected fault) |
| Response | Agents (local Gemma via Ollama, Python guards) | Demo suppliers A–D, OEM complaints, seed 8Ds |

## Run

```bash
pip install -r requirements.txt            # PyTorch: see the comment in requirements.txt

# 1. Simulate a shift into the ledger, then run the drift engine
python -m nirikshak.simulate.shift --db outputs/ledger.db --fresh
python -m nirikshak.drift.engine --db outputs/ledger.db

# 2. Dashboard. Sidebar switch "Supplier": Overview, Live inspection, Drift & sensors, Complaints & 8D,
#    Evidence ledger; "OEM": OEM view (suppliers, lots, quality passports), Failure patterns
python -m nirikshak.oem.suppliers --fresh  # 4 simulated supplier ledgers + knowledge base (else built on first OEM visit)
streamlit run app.py

# 3. Agents CLI: complaint -> 8D PDF, with per-step timings
ollama pull gemma3:4b                      # local LLM; model via NIRIKSHAK_LLM
python -m nirikshak.agents.graph "Lot 47: 3 screws with damaged threads"

pytest                                     # no Ollama needed (fake LLM)
```

The LLM never computes facts. Ledger queries, statistics, drift detection and past-8D retrieval are plain Python.
Gemma writes only the narrative (D2 What row, D4 hypothesis / 5-Why / escape point, D5–D7). Its output is forced
to a JSON schema, and every number and part ID it writes is checked against the ledger. Numbers, machine codes,
ratings and sampling rates copied from a retrieved past 8D are rejected, as are data field names in the text. If a check fails, the
model gets one retry with the error, then that section falls back to template text. Each section of the PDF says
who wrote it. The report stays a draft until a person signs it.

Without Ollama (hosted demo), or with `NIRIKSHAK_DEMO_REPLAY=1`, the narrative is replayed from a recorded Gemma
run (`nirikshak/report/samples/lot47_8d_agents.json`). It is re-checked by the same guards and merged with fresh
ledger facts.

> **Current status (29 Nov 2026): the hosted demo has the OEM portal and failure-pattern knowledge base, and shows
> the template narrative; live Gemma runs on the laptop.**
> The dashboard has two sections: Supplier (Overview, Live inspection, Drift & sensors, Complaints & 8D, Evidence
> ledger) and OEM (OEM view with four simulated suppliers and per-lot quality passports, Failure patterns). The
> knowledge base holds 7 synthetic seed entries (4 fictional past 8Ds, 3 template 8Ds of the simulated suppliers
> that drift). 201 tests pass (`pytest`, fake LLM), and `scripts/check_demo.py` passes all seven pages on the
> hosted bundle. The matched pattern now goes into the root-cause agent's prompt; that path is tested with the fake
> LLM only and has not yet been run with live Gemma.
>
> Narrative (unchanged since 28 Nov):
> The recorded run in the repo predates the current guards and is rejected by them, so the hosted demo falls back
> to the sample 8D text (all facts, times and part IDs still from the ledger, and the PDF says so). It was not
> re-recorded because no recent live run was fully correct on review: with gemma3:4b and gemma4:e2b, every
> section passed the guards, but each run had a reasoning error in the 5-Why chain (for example, attributing the
> drift alert to vibration, or the missing PM check to the missing hold rule). Those are wording errors that the
> number / ID / timing guards cannot catch, which is why a person reviews and signs every 8D.

## OEM portal and quality passports

`nirikshak/oem/suppliers.py` simulates four suppliers by running the same shift simulator with different seeds
and scenarios, each into its own ledger file with its own hash chain (`outputs/suppliers/<a-d>/ledger.db`), and
runs the drift engine on each. They are named "Demo supplier A–D (simulated)" everywhere:

| Supplier | Scenario | Drift lot | Leading signal |
|---|---|---|---|
| Demo supplier A (simulated) | the Lot 47 case: fixture clamp wear (default simulator config, seed 47) | L47 | vib_rms |
| Demo supplier B (simulated) | temperature drift, mostly thread damage (seed 12) | L14 | temp_c |
| Demo supplier C (simulated) | clean shift (seed 30) | — | — |
| Demo supplier D (simulated) | motor-current drift, mostly head / neck scratches (seed 61) | L63 | current_a |

The simulator's `drift_signal` option picks the sensor that leads the fault; the default (vib_rms) produces the
same shift as before. For each supplier with a drift, a simulated OEM complaint is investigated (template
narrative, no LLM) and the 8D is signed by "Demo QE (simulated)". The 8D template narrative now follows the leading
signal (`nirikshak/report/signal_templates.py`), so a temperature drift is not blamed on a clamp.

A **quality passport** per lot (`nirikshak/oem/passport.py`) is computed from the supplier's ledger: parts
inspected and whether every serial 1..N has a ledger row (100% inspection), PASS / REJECT, operator-confirmed
defects, drift events, 8D status (none / draft / signed), the lot head hash, digests over the lot's `parts` and
`labels` row hashes, and `verify_chain()` status. It exports as JSON and PDF. **Verify passport** recomputes it
from the ledger: re-hashes every part row of the lot, verifies both chains and compares each count and digest
(the OEM view can also verify an uploaded passport JSON). The **OEM view** page lists the suppliers (lots,
100%-inspected, chain status, open drift alerts, open 8Ds, quality status) and each supplier's lots and passports.

## Failure-pattern knowledge base

`nirikshak/oem/kb.py`: an append-only `kb` table (`outputs/suppliers/kb.db`), hash-chained with the same rule as
the ledger. Every signed 8D adds an entry: supplier, lot, 8D reference, leading signal, defect types, root-cause
category, corrective action, date. Seeds, all marked synthetic: the four past 8Ds in
`nirikshak/agents/kb/past_8d/` and the signed 8D of each simulated supplier with a drift (seven entries).

Pattern matching is plain Python: entries are grouped by (leading signal, defect type), with MVTec classes and
past-8D defect text mapped to one family (thread damage, scratch / burr, deformation). Each pattern has its case
count (distinct supplier + lot), the suppliers it was seen at, and its most common root cause and fix. The
**Failure patterns** page shows the patterns and their entries. On **Complaints & 8D**, the root cause shows
"Matched known pattern: … (seen N times across M suppliers)", and the root-cause agent gets the matched pattern
(label, root-cause category, fix; no counts) as context; its text is added to the past-case copy guard.

## Hosted demo (Streamlit Community Cloud)

```bash
python scripts/build_demo.py                      # regenerates streamlit_demo/ (git-ignored here), ~28 MB
python scripts/check_demo.py streamlit_demo       # smoke test: all seven pages + Investigate, no network
```

`streamlit_demo/` is its own git repo, pushed to <https://github.com/krishnaswamykv2/nirikshak-demo> and
deployed on Streamlit Community Cloud (main file `app.py`). It holds the dashboard code, a slim
`requirements.txt` (no torch, anomalib, CUDA or Ollama), a ledger built fresh from one simulated shift
(`demo/ledger.db`), and only the 49 MVTec AD screw test images and 49 heatmaps that shift uses, resized to
768 px. When `demo/ledger.db` is present, `app.py` defaults to `NIRIKSHAK_DEMO_REPLAY=1` on that ledger, so no
secrets are needed: no model and no LLM calls; Investigate uses the recorded Gemma run where it passes the
current guards, else the template, and the page says so. The demo README and the dashboard footer carry the
MVTec AD attribution and the CC BY-NC-SA 4.0 note.

## Measured results

| What | Result | Source |
|---|---|---|
| PatchCore, MVTec AD screw: image AUROC | 0.967 (160 test images) | `nirikshak/inspect/recipes/screw.json` |
| PatchCore, MVTec AD screw: pixel AUROC | 0.989 (ground-truth masks, test split) | `screw.json` → `pixel_auroc`, measured with `python -m nirikshak.inspect.evaluate` |
| Drift engine, 10 simulator seeds | 10/10 seeds: one alert, raised before the first confirmed defect (16.5–22.5 min earlier, mean 19.5); leading signal vib_rms found in 10/10 (4.0–16.0 min before the score drift, mean 10.5); 0 false alerts on the 3 normal lots; hash chain verified 10/10 | `bench/drift_seeds.csv` |
| Complaint → 8D PDF (Lot 47, gemma3:4b on RTX 4060 laptop, current guards) | 59.7 s total, incl. one guard retry each in root cause and report (trace 14.0, root cause 16.3, report 19.5, render 7.9) | `python -m nirikshak.agents.graph`, 28 Nov 2026 |
| Same with gemma4:e2b | 153.8 s total (first LLM call 111.4 s, incl. model load); no retries | same |
| Same, gemma3:4b, earlier guard version, model already loaded, no retries | 23.8 s | same |

The image AUROC and the reject threshold are measured on the same MVTec test set, so they are optimistic.

### CPU inference (OpenVINO, PatchCore screw, 160 test images, batch 1)

Measured 29 Nov 2026 on the laptop CPU (Intel Core i7-14650HX, 16 cores / 24 threads, OpenVINO 2026.4.1) with
`python bench/run.py`. The 4-thread rows limit OpenVINO to 4 threads on the same laptop as a Pi-class constraint;
they are **not** Raspberry Pi measurements. "Incl. read" = PNG read + resize + inference. Raw rows: `bench/results.csv`.

| Setting | Precision | Size on disk | Inference mean / p95 | Incl. read mean / p95 | Parts/min | Image AUROC |
|---|---|---|---|---|---|---|
| All threads (24) | FP32 | 301.0 MB | 1366.9 / 1444.6 ms | 1432.4 / 1506.0 ms | 41.9 | 0.9697 |
| All threads (24) | INT8 | 277.3 MB | 1275.2 / 1332.7 ms | 1334.3 / 1391.7 ms | 45.0 | 0.8563 |
| 4-thread CPU, Pi-class constraint | FP32 | 301.0 MB | 881.6 / 890.9 ms | 935.4 / 947.7 ms | 64.1 | 0.9697 |
| 4-thread CPU, Pi-class constraint | INT8 | 277.3 MB | 791.2 / 802.5 ms | 843.0 / 859.8 ms | 71.2 | 0.8563 |

Export: `python -m nirikshak.inspect.export_int8` (INT8 = NNCF post-training quantization, calibrated on the 300
train/good images only). INT8 quantizes the WideResNet backbone, but PatchCore's 32768 x 1536 float32 memory
bank and its nearest-neighbour search stay float, so the size drops only 8%. INT8 also loses image AUROC
(0.970 -> 0.856), so FP32 stays the inspection model for now.


## Data licence

MVTec AD is licensed **CC BY-NC-SA 4.0** (non-commercial). The dataset is not in this repo (`data/` is
git-ignored). Heatmaps and scores derived from it are for this non-commercial prototype only. The past 8D reports
in `nirikshak/agents/kb/past_8d/` are synthetic.

## Font licence

The dashboard self-hosts its fonts in `static/fonts/` (served by Streamlit static serving, so the app needs no
network): Archivo and IBM Plex Sans / IBM Plex Mono, all under the **SIL Open Font License 1.1**. The licence texts
are in `static/fonts/OFL-Archivo.txt` and `static/fonts/OFL-IBMPlex.txt`.
