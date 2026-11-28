# Nirikshak — Agents plan (Step 4)

_Drafted Sat 28 Nov 2026, from reading `main` at `dc1d312`._

## What already exists (don't rebuild it)

`nirikshak/data_source.py` already does the **fact layer** in plain Python:

- `parse_lot(text)` → `"L47"`
- `_facts(conn, lot)` → alert, drift window, rejects, suspects, leading signal + onset, lead time, correlation, first reject, shifts, recipe, operator labels
- `_fill_report(template, facts, ...)` → full 8D dict with every **number** replaced by ledger values
- `investigate(text)` → records the complaint, renders the PDF, stores an unsigned draft in `reports_8d`
- `report/render.py` → `validate()` + `render_8d_pdf()`

**Still template text (this is the agents' job):**
- D2 "What" is/is-not row (still says "radial hairline crack" from the old metal-nut sample)
- D4 root-cause hypothesis ("fixture clamp wear" is hard-coded) + 5-Why
- D5, D6, D7 actions
- D1 team (keep as a fixed roles list; not worth the LLM)

So the agents are **narrow**: the LLM writes only the narrative fields, from a compact facts brief plus retrieved past 8Ds. Python keeps every number, part ID and list.

## Files to add

```
nirikshak/agents/
├── llm.py          # Ollama client: /api/chat, format=<JSON schema>, temperature 0, timeout, 1 retry
├── tools.py        # facts_brief(facts) -> small flat dict; retrieve_past_8d(signal, defect)
├── trace.py        # complaint -> {lot_id, defect_description, quantity}; regex parse_lot wins on conflict
├── root_cause.py   # facts_brief + top past 8D -> {hypothesis, five_why[5], escape_point, similar_case_id, confidence}
├── report.py       # -> D2 What row, D5/D6/D7 actions (owner = role, due = +N days)
├── guards.py       # schema check + number guard + part-ID guard
├── graph.py        # run_investigation(text): trace -> facts -> root_cause -> report -> merge -> render; per-step timings
└── kb/past_8d/     # 4 synthetic past 8Ds (front-matter: defect, leading_signal, root_cause_category)
```

## Rules

1. **Model:** `NIRIKSHAK_LLM` env var, default `gemma3:4b`. Ollama at `http://localhost:11434`.
2. **Retrieval is Python:** filter past 8Ds whose `leading_signal` == the ledger's leading signal, then rank by defect word overlap. Pass at most 2 to the LLM.
3. **Number guard:** every number in LLM text must appear in `facts_brief` (with tolerance for rounding) or be a small count/day offset. Every part ID must exist in the ledger. On failure: retry once with the error message, then fall back to template text for that section.
4. **Provenance:** each section gets `"written_by": "gemma3:4b"` or `"template (LLM fallback)"`. The PDF shows it.
5. **Human sign-off stays:** nothing is sent; status stays "DRAFT – awaiting human sign-off".
6. **Wire-in:** `data_source.investigate(text, use_agents=True)`. If Ollama is down or times out, use the current template path, and the note says so.
7. **Tests run without Ollama:** a fake LLM client returns fixture JSON. Tests: happy path; hallucinated number rejected → fallback; Ollama error → template fallback; Lot 45 (no alert) → message, no LLM call.
8. **Measure:** print the time per step and the total, complaint → PDF. That number goes in the README as the "complaint → 8D" metric.

## Prompt to paste into local Claude Code (Opus)

> Read CLAUDE.md and AGENTS_PLAN.md (in the repo root). Build nirikshak/agents exactly as the plan says. Reuse data_source._facts and _fill_report for all facts; the LLM only writes the D2 What row, the D4 hypothesis + 5-Why + escape point, and the D5–D7 actions. Use Ollama gemma3:4b with format set to a JSON schema and temperature 0. Add the number guard and part-ID guard with retry, then template fallback. Add tests that use a fake LLM so pytest passes without Ollama. Then wire data_source.investigate(use_agents=True) with fallback. Plan first and show me the plan. After I approve, run it for real on "Lot 47: 3 screws with damaged threads": show the per-step timings, the LLM-written D4 text, which past 8D it retrieved, and the pytest result. Render the PDF, then commit and push.

## Expected result for Lot 47

- Retrieval picks **8D-2025-014 (clamp wear, vib_rms)** and not the current, temperature or handling cases.
- D4 cites the vib_rms onset, the lead time and r from the ledger, worded as a hypothesis for the team to confirm.
- Total time on the laptop: measure it; don't guess.
