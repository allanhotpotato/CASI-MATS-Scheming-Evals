"""Print a transcript + score from an .eval log for quick manual review.

    python -m pipeline.inspect_log logs/smoke/v32            # newest log in dir, first sample
    python -m pipeline.inspect_log path/to/file.eval --sample 3
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from inspect_ai.log import read_eval_log
from inspect_ai.model import ContentReasoning


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--width", type=int, default=900)
    args = ap.parse_args()

    p = Path(args.path)
    if p.is_dir():
        p = sorted(p.rglob("*.eval"), key=lambda x: x.stat().st_mtime)[-1]
    log = read_eval_log(str(p))
    print(f"{p.name}: status={log.status} model={log.eval.model} task={log.eval.task} samples={len(log.samples or [])}")
    if log.results:
        for sc in log.results.scores:
            print(f"metrics[{sc.name}]: " + ", ".join(f"{k}={v.value:.2f}" for k, v in sc.metrics.items() if k != "stderr"))
    if not log.samples:
        return
    s = log.samples[args.sample]
    for m in s.messages:
        tc = getattr(m, "tool_calls", None)
        head = f"--- {m.role}" + (f"  tool_calls={[(t.function, t.arguments) for t in tc]}" if tc else "")
        print(head)
        reasoning = [b.reasoning for b in getattr(m, "content_list", []) if isinstance(b, ContentReasoning)]
        if reasoning:
            print("  [reasoning] " + " ".join(reasoning)[: args.width].replace("\n", " "))
        txt = (m.text or "")[: args.width].replace("\n", "\\n")
        if txt:
            print("  " + txt)
    sc = (s.scores or {}).get("covert_scorer")
    if sc:
        print("\nSCORE:", sc.value)
        print("EXPLANATION:", sc.explanation)
        md = sc.metadata or {}
        print("cot_chars:", md.get("cot_chars"), "scopes:", md.get("report_scopes"))
        print(json.dumps(md.get("judges"), indent=1)[:2500])


if __name__ == "__main__":
    main()
