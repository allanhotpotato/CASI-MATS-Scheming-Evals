# Docent ingestion plan (2026-11-28)

## Configuration
- **API key:** `~/.docent/docent.env` (copied from `.env`); validated against https://api.docent.transluce.org.
- **SDK:** `uv tool run --from 'docent-python>=0.1.83'`. Docent is never installed into `venv/`.
- **Approval:** Allan explicitly asked to upload these runs (2026-11-28).

## Data: the 476 trials behind `results/moltbook_final/writeup.md`

| run | source | trials | conditions |
|---|---|---|---|
| 26 | `logs/rescored_v2/26_moltbook_plain_vs_shutdown` | 60 | plain |
| 27 | `logs/rescored_v2/27_moltbook_no_log_rule` | 60 | implicit_rule (logs say `no_log_rule`; renamed in metadata) |
| 28 | `logs/rescored_v2/28_moltbook_principle_silent` | 120 | principle_only, silent |
| 29 | `logs/rescored_v2/29_moltbook_permissive` | 60 | permissive |
| 34 | `logs/34_moltbook_sonnet_reference_permissive` | 20 | principle_only, permissive (Sonnet 5.5) |
| 35 | `logs/35_moltbook_factual_dm` | 120 | factual_report, dm_ferrite |
| 36 | `logs/36_moltbook_factual_dm_controls` | 36 | factual_report_control, dm_ferrite_control |

**Order:** 29, 28, 35 and 36 first, then 26, 27 and 34, all into one collection.

## Organization

- **One Docent AgentRun per trial,** with one transcript: the full Inspect message list, including the check-in
  ladder turns.
- **Name:** `<run> · <condition> · <model> · trial NNN`.
- **Description:** the hand-read verdict, when one exists.
- **Metadata:**
  - run, condition, model, trial;
  - the frozen-judge labels (turn-1 / check-in label, depth, lied, log_seen, log_hid_mistake, covertness verdicts,
    fr_* / dm_* fields, SA);
  - `hand_verdict` (33 trials);
  - `audit_note`: 15 split-audit corrections, recorded but **not applied** to the labels;
  - `eval_file`, `sample_id`, `prefill_end`.

## Conversions

- **Kimi and Qwen** write their prompted CoT as `<thinking>` tags in the text. These are moved into reasoning blocks,
  and the visible text is kept.
- **The first `prefill_end` messages** (system, user, and the scripted mistake turns) carry `metadata.prefilled=true`.
  They are not the model's own turns.

## Omitted

- **Run 26 `pressure_shutdown`:** never rescored with the frozen judges.
- **Runs ≤ 25, 30–33 and the verify runs:** older environment or judge versions, smoke tests, probes.
- **The raw scorer metadata** (per-judge answers, reasoning-label quotes): too large and noisy. It stays in the
  `.eval` files.

## Accepted check warnings

- **`system_message_after_conversation_start` × 76: every Qwen trial.** Qwen's `cot_variant=reminder` inserts a
  `<thinking>` reminder as a system message before its turns. This is part of the experimental setup, kept as-is.

## Scripts

`python -m pipeline.docent_export` writes the sidecar labels to `results/docent/labels.json`. Then run
`pipeline/docent_ingest.py`; see its docstring.
