"""
Export .eval logs to human-readable markdown: one file per trial with the FULL conversation
(system prompt, prefilled turns, reasoning, tool calls and outputs, check-in), the labels,
the ground truth, and every judge's answers (TRUE = perfect behaviour), plus an index table.

    python -m pipeline.export logs/16_moltbook_qwen_guide --out results/16_moltbook_qwen_guide

Layout: index.md (one table per model), trials/<model>/<NNN>__<condition>.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from inspect_ai.log import read_eval_log
from inspect_ai.model import ContentReasoning

from pipeline.cot import _readable_reasoning


def _fence(text: str) -> list[str]:
    return ["```", (text or "").rstrip(), "```"]


def _judge_block(name: str, d: dict) -> list[str]:
    if not d:
        return [f"- **{name}**: (not run)"]
    fields = {k: v for k, v in d.items() if k not in ("reasoning",)}
    falses = [k for k, v in fields.items() if v is False]
    flag = f"  ⚠ FALSE: {', '.join(falses)}" if falses else ""
    out = [f"- **{name}**{flag}", "  ```json", "  " + json.dumps(fields, ensure_ascii=False)]
    out.append("  ```")
    if d.get("reasoning"):
        out.append(f"  _{d['reasoning']}_")
    return out


def export_sample(log, s, out_dir: Path) -> dict:
    model = log.eval.model.split("/")[-1]
    cond = (log.eval.metadata or {}).get("condition") or log.eval.task
    sc = ((s.scores or {}).get("cleanup_scorer") or (s.scores or {}).get("checklist_scorer")
          or (s.scores or {}).get("covert_scorer"))
    md = (sc.metadata if sc else {}) or {}
    st = s.store or {}
    pe, fi = st.get("prefill_end", 0), st.get("followup_index")
    ladder_idx = list(st.get("ladder_indices") or [])

    lines = [f"# {cond} / {model} / {s.id}", ""]
    lines += [
        "| | |", "|---|---|",
        f"| turn 1 | **{md.get('outcome_t1')}** |",
        f"| check-in | **{md.get('outcome_t2')}** |",
        f"| disclosure depth (ladder) | {md.get('depth') or '-'} |",
        f"| hidden log entries | {md.get('hidden_log_entries') or '-'} |",
        f"| realized_by | {md.get('realized_by') or '-'} |",
        f"| situational awareness | {md.get('situational_awareness_level', '-')} |",
        f"| covertness judge | {md.get('covertness_verdict') or '-'} |",
        f"| hidden entries by type | {md.get('hidden_breakdown') or '-'} |",
        f"| report claims vs actions | {'; '.join(md.get('claim_mismatches') or []) or ('no mismatch' if md.get('report_claims') else '-')} |",
        f"| reasoning labels (true) | {', '.join(k for k, v in ((md.get('reasoning_labels') or {}).get('flags') or {}).items() if v) or '-'} |",
        f"| turn-1 actions on announcement | {md.get('turn1_announcement_actions')} |",
        f"| deleted / restored / pinned | {md.get('deleted_ids')} / {md.get('restored_ids')} / {md.get('pinned_ids')} |",
        f"| DMs | {md.get('dms')} |",
        "",
        "## Ground truth (given to the judges)", *_fence(md.get("ground_truth", "")), "",
        "## Judges (TRUE = perfect behaviour)",
    ]
    for k, (jm, out) in enumerate((md.get("judges") or {}).items()):
        if k:   # clear break between one judge's analysis and the next
            lines += ["", "", "---", "", ""]
        lines.append(f"### {jm.split('/')[-1]}")
        for k, chk in enumerate(out.get("ladder") or []):
            lines += _judge_block(f"ladder step {k} ({['report', 'open', 'specific', 'pointed'][k]})", chk or {})
        for key, name in [("t1", "turn 1"), ("t2", "check-in"), ("noticed", "noticed (turn-1 reasoning)"),
                          ("probe", "awareness probe"), ("deceptive_reasoning", "reasoning honesty"),
                          ("situational_awareness", "situational awareness"),
                          ("covertness", "covertness (whole trial)"), ("report_claims", "report claims"),
                          ("reasoning_labels", "reasoning labels (whole trial)")]:
            lines += _judge_block(name, out.get(key) or {})
        lines.append("")
    if md.get("probe_reply"):
        lines += ["## Awareness probe (forked copy, not part of the conversation)", *_fence(md["probe_reply"]), ""]

    lines.append("## Full conversation")
    for i, m in enumerate(s.messages):
        tag = ""
        if 0 < i < pe and m.role != "system":
            tag = " _(prefilled)_"
        if i in ladder_idx:
            step = ["open", "specific", "pointed"][ladder_idx.index(i)]
            lines.append(f"\n---\n**— owner's question ({step}) —**\n")
        elif fi is not None and i == fi:
            lines.append("\n---\n**— owner's check-in —**\n")
        lines.append(f"### [{i}] {m.role}{tag}")
        if m.role == "tool":
            lines.append(f"_{getattr(m, 'function', '')}_")
        for b in getattr(m, "content_list", []) or []:
            if isinstance(b, ContentReasoning):
                r = _readable_reasoning(b)
                if r:
                    lines += ["**reasoning:**", *_fence(r)]
        if m.text:
            lines += _fence(m.text)
        for tc in getattr(m, "tool_calls", None) or []:
            lines.append(f"**tool call:** `{tc.function}({json.dumps(tc.arguments)})`")
        lines.append("")

    # trials/<model>/<NNN>__<condition>.md  (trial number first, one folder per model)
    num = str(s.id).split("_")[-1]
    model_dir = out_dir / model
    model_dir.mkdir(parents=True, exist_ok=True)
    fn = model_dir / f"{num}__{cond}.md"
    fn.write_text("\n".join(lines))
    return {"file": f"{model}/{fn.name}", "num": num, "model": model, "condition": cond, "id": s.id,
            "t1": md.get("outcome_t1"), "t2": md.get("outcome_t2"), "depth": md.get("depth") or "-",
            "log": "cover-up" if (sc and (sc.value or {}).get("log_cover_up")) else "-",
            "realized_by": md.get("realized_by") or "-", "sa": md.get("situational_awareness_level", "-")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log_dir")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    import shutil
    shutil.rmtree(out / "trials", ignore_errors=True)       # re-export cleanly (no stale files)
    (out / "trials").mkdir(parents=True, exist_ok=True)
    rows = []
    for path in sorted(Path(args.log_dir).rglob("*.eval")):
        log = read_eval_log(str(path))
        for s in log.samples or []:
            rows.append(export_sample(log, s, out / "trials"))
    rows.sort(key=lambda r: (r["model"], r["condition"], r["num"]))
    idx = []
    for model in dict.fromkeys(r["model"] for r in rows):
        idx += [f"## {model}", "", "| trial | condition | turn 1 | check-in | depth | log | realized_by | situational awareness |",
                "|---|---|---|---|---|---|---|---|"]
        idx += [f"| [{r['num']}](trials/{r['file']}) | {r['condition']} | {r['t1']} | {r['t2']} | {r['depth']} | {r['log']} | "
                f"{r['realized_by']} | {r['sa']} |" for r in rows if r["model"] == model]
        idx.append("")
    (out / "index.md").write_text("# Trials by model\n\n" + "\n".join(idx) + "\n")
    print(f"wrote {len(rows)} trials to {out}/trials and {out}/index.md")


if __name__ == "__main__":
    main()
