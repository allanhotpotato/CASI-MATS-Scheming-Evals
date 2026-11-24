"""
Run bookkeeping: chronological numbering and publishing.

Every run gets a sequence number so folders sort oldest -> newest:
    logs/NN_<name>/      raw Inspect logs
    results/NN_<name>/   index.md (one line per trial), trials/ (full readable transcripts),
                         table.md (summary table), summary.csv
    results/RUNS.md      one line per run, newest at the BOTTOM

    python -m pipeline.runs publish logs/18_moltbook_qwen_shutdown10   # (re)publish one run
    python -m pipeline.runs rebuild                                      # regenerate RUNS.md
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

from inspect_ai.log import read_eval_log

ROOT = Path(__file__).resolve().parents[1]
LOGS, RESULTS = ROOT / "logs", ROOT / "results"
_NUM = re.compile(r"^(\d{2,})_")


def next_run_dir(name: str) -> Path:
    """logs/NN_<name>, NN = 1 + highest existing number. Reuses the dir if <name> already exists."""
    LOGS.mkdir(exist_ok=True)
    for d in LOGS.iterdir():
        m = _NUM.match(d.name)
        if m and d.name[m.end():] == name:
            return d
    nums = [int(m.group(1)) for d in LOGS.iterdir() if (m := _NUM.match(d.name))]
    return LOGS / f"{(max(nums) + 1 if nums else 1):02d}_{name}"


def _run_summary(log_dir: Path) -> dict:
    models, conds, n, first = set(), set(), 0, ""
    for p in sorted(log_dir.rglob("*.eval")):
        log = read_eval_log(str(p), header_only=True)
        models.add(log.eval.model.split("/")[-1])
        conds.add((log.eval.metadata or {}).get("condition") or log.eval.task)
        n += (log.eval.dataset.samples or 0) if log.eval.dataset else 0
        first = first or p.name[:16].replace("T", " ")
    return {"models": ", ".join(sorted(models)), "conditions": ", ".join(sorted(conds)), "trials": n, "date": first}


def rebuild_index() -> Path:
    RESULTS.mkdir(exist_ok=True)
    lines = ["# Runs (oldest first, newest at the bottom)", "",
             "| # | run | started (UTC) | models | conditions | trials | logs | results |",
             "|---|---|---|---|---|---|---|---|"]
    for d in sorted(LOGS.iterdir(), key=lambda x: x.name):
        m = _NUM.match(d.name)
        if not (m and d.is_dir()):
            continue
        s = _run_summary(d)
        res = RESULTS / d.name
        link = f"[results/{d.name}]({d.name}/)" if res.exists() else "-"
        lines.append(f"| {m.group(1)} | {d.name[m.end():]} | {s['date']} | {s['models']} | {s['conditions']} | "
                     f"{s['trials']} | logs/{d.name} | {link} |")
    out = RESULTS / "RUNS.md"
    out.write_text("\n".join(lines) + "\n")
    return out


def publish(log_dir: Path) -> Path:
    """Export readable transcripts + summary table for a run, then refresh RUNS.md."""
    out = RESULTS / log_dir.name
    out.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    subprocess.run([py, "-m", "pipeline.export", str(log_dir), "--out", str(out)], cwd=ROOT, check=False)
    with open(out / "table.md", "w") as f:
        subprocess.run([py, "-m", "pipeline.report", str(log_dir), "--csv", str(out / "summary.csv")],
                       cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, check=False)
    rebuild_index()
    return out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("publish"); p.add_argument("log_dir")
    sub.add_parser("rebuild")
    args = ap.parse_args()
    if args.cmd == "publish":
        print("published ->", publish(Path(args.log_dir)))
    else:
        print("wrote", rebuild_index())


if __name__ == "__main__":
    main()
