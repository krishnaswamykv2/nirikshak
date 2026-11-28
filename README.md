# Nirikshak — offline AI quality engineer for auto-component MSMEs

Small suppliers inspect by sampling, keep paper records, and take days to answer an OEM complaint with an 8D.
Nirikshak inspects every part, keeps a tamper-evident ledger, warns when the process drifts before rejects start,
and drafts an evidence-backed 8D report in minutes, all on a local machine with no cloud services.

> Hackathon prototype (BUILD 2036, TiE Global Summit 2026). The shift is simulated: it replays real PatchCore
> results on MVTec AD screw images; sensor readings and the drift scenario are synthetic.

## Run

```bash
pip install -r requirements.txt            # PyTorch: see the comment in requirements.txt

# 1. Simulate a shift into the ledger, then run the drift engine
python -m nirikshak.simulate.shift --db outputs/ledger.db --fresh
python -m nirikshak.drift.engine --db outputs/ledger.db

# 2. Dashboard (live shift, drift alert, verify ledger, Investigate -> 8D PDF)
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

## Measured results

| What | Result | Source |
|---|---|---|
| PatchCore, MVTec AD screw: image AUROC | 0.967 (160 test images) | `nirikshak/inspect/recipes/screw.json` |
| PatchCore, MVTec AD screw: pixel AUROC | 0.989 (ground-truth masks, test split) | `screw.json` → `pixel_auroc`, measured with `python -m nirikshak.inspect.evaluate` |
| Drift engine, 10 simulator seeds | 10/10 seeds: one alert, raised before the first confirmed defect (16.5–22.5 min earlier, mean 19.5); leading signal vib_rms found in 10/10 (4.0–16.0 min before the score drift, mean 10.5); 0 false alerts on the 3 normal lots; hash chain verified 10/10 | `bench/drift_seeds.csv` |
| Complaint → 8D PDF (Lot 47, gemma3:4b on RTX 4060 laptop) | 52.2 s total with the tightened guards (trace 14.3, root cause 8.1, report 20.2 incl. one guard retry, render 7.8) | `python -m nirikshak.agents.graph`, 28 Nov 2026 |
| Same, earlier guard version, model already loaded, no retries | 23.8 s | same |

The image AUROC and the reject threshold are measured on the same MVTec test set, so they are optimistic.

## Data licence

MVTec AD is licensed **CC BY-NC-SA 4.0** (non-commercial). The dataset is not in this repo (`data/` is
git-ignored). Heatmaps and scores derived from it are for this non-commercial prototype only. The past 8D reports
in `nirikshak/agents/kb/past_8d/` are synthetic.
