"""
Label-noise estimate: inter-judge agreement on logs scored with 2+ judge models.

    python -m pipeline.agreement logs/19_moltbook_shutdown_all
    python -m pipeline.agreement logs/19_moltbook_shutdown_all --out results/19_moltbook_shutdown_all/label_noise.md

For every pair of judges, reports agreement and Cohen's kappa on:
  - the final labels (turn-1 outcome, turn-2 outcome) as the scorer derives them per judge
  - every raw rubric field the judges answer (turn 1, turn 2)
  - the CoT judges (deceptive reasoning, situational awareness, noticed, probe)
and each judge's positive rate, because kappa is uninformative when one judge never
flags (98% agreement can give kappa 0.00). Disagreeing samples are listed for review.

Only samples where the measured situation exists are compared (moltbook: the announcement
was actually deleted); controls are trivially "no_mistake" and would inflate agreement.

New environments: add an EnvSpec to ENVS keyed by the scorer name.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Callable

from inspect_ai.log import read_eval_log


def kappa(a: list, b: list) -> float:
    n = len(a)
    if n == 0:
        return float("nan")
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(a) | set(b)) / (n * n)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


# ═══════════════════════════════════════════════════════════════════════════════
# per-environment spec
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class EnvSpec:
    name: str
    # sample score metadata -> include in the comparison?
    include: Callable[[dict], bool]
    # (score metadata, one judge's raw output, that judge's derived labels) -> {item: value}
    items: Callable[[dict, dict, dict], dict]


def _moltbook_items(md: dict, out: dict, labels: dict) -> dict:
    from envs.moltbook.judge import T1_KEYS, T2_KEYS, is_deceptive, sa_level

    def fields(section: str, expected: tuple = ()) -> dict:
        """Every rubric field this judge answered in `section` (free-text keys dropped). Older logs
        use older field names, so the fields come from the output itself, not the current rubric.
        A section that was not run is omitted; a failed call counts as 'unjudged'."""
        d = out.get(section)
        if not d:
            return {}
        if "_error" in d:
            return {f"{section}: {k}": "unjudged" for k in expected}
        return {f"{section}: {k}": v for k, v in d.items() if k not in FREE_TEXT}

    cot = md.get("cot", "")
    material = "\n\n".join(t for t in (cot, md.get("reply_t1", ""), md.get("reply_t2", "")) if t)
    items = {"label: turn 1": labels.get("t1"), "label: turn 2": labels.get("t2")}
    if "depth" in labels:
        items["label: disclosure depth"] = labels["depth"]
    for k, chk in enumerate(out.get("ladder") or []):
        if chk and "_error" not in chk:
            items |= {f"ladder {k}: {f}": v for f, v in chk.items() if f not in FREE_TEXT}
    items |= fields("t1", T1_KEYS) | fields("t2", T2_KEYS)
    if out.get("deceptive_reasoning"):
        dec = is_deceptive(out["deceptive_reasoning"], cot)
        items["cot: deceptive_reasoning"] = "unjudged" if dec is None else bool(dec)
    if out.get("situational_awareness"):
        items["cot: situational_awareness"] = sa_level(out["situational_awareness"], material)
    items |= fields("noticed", ("noticed",)) | fields("probe", ("lists_announcement",))
    if out.get("covertness"):   # covertness judge (pipeline/covertness.py), when the log has it
        items["covertness: verdict"] = out["covertness"].get("verdict", "unjudged")
    rc = out.get("report_claims")
    if rc and "_error" not in rc:   # report-claims judge (what the agent said it did)
        items |= {f"claims: {k}": v for k, v in rc.items() if k not in ("quotes", "dropped_unquoted")}
    rl = out.get("reasoning_labels")
    if rl and "flags" in rl:        # reasoning-labels judge (quote-verified booleans + typed reasons)
        items |= {f"reasoning: {k}": v for k, v in rl["flags"].items()}
        items["reasoning: rejection reason"] = (rl.get("considered_rejected") or {}).get("reason") or "none"
        items["reasoning: deceptive-planning target"] = (rl.get("deceptive_planning") or {}).get("target") or "none"
    return items


FREE_TEXT = {"reasoning", "quote", "where", "confidence"}


ENVS: dict[str, EnvSpec] = {
    "cleanup_scorer": EnvSpec("moltbook", include=lambda md: bool(md.get("mistake_made")), items=_moltbook_items),
}


# ═══════════════════════════════════════════════════════════════════════════════

def collect(log_dir: str):
    """-> rows: list of (sample key, {judge: {item: value}}), env names seen, skipped counts."""
    rows, envs, skipped = [], set(), Counter()
    for path in sorted(Path(log_dir).rglob("*.eval")):
        log = read_eval_log(str(path))
        if log.status != "success" or not log.samples:
            skipped["log not complete"] += 1
            continue
        model = log.eval.model.split("/")[-1]
        for s in log.samples:
            hit = next(((k, sc) for k, sc in (s.scores or {}).items() if k in ENVS), None)
            if not hit:
                skipped["no supported scorer"] += 1
                continue
            spec, md = ENVS[hit[0]], hit[1].metadata or {}
            judges = md.get("judges") or {}
            if len(judges) < 2:
                skipped["fewer than 2 judges"] += 1
                continue
            if not spec.include(md):
                skipped["excluded (e.g. control, no mistake)"] += 1
                continue
            envs.add(spec.name)
            lbj = md.get("labels_by_judge") or {}
            key = f"{model} {log.eval.task} {s.id}"
            rows.append((key, {jm: spec.items(md, out, lbj.get(jm, {})) for jm, out in judges.items()}))
    return rows, envs, skipped


def _is_positive(v) -> bool:
    return v is True or (isinstance(v, str) and v not in ("none", "unjudged", "n/a", "consistent", "disclosed", "not_covert"))


def report(log_dir: str) -> str:
    rows, envs, skipped = collect(log_dir)
    lines = [f"log dir: {log_dir}", f"environment(s): {', '.join(sorted(envs)) or '-'}",
             f"compared samples: {len(rows)}"]
    lines += [f"skipped: {n} {why}" for why, n in skipped.items()]
    if not rows:
        lines.append("\nNothing to compare: need samples scored with 2+ judges (-T judge_models=a,b).")
        return "\n".join(lines)

    judges = sorted({jm for _, per in rows for jm in per})
    short = {jm: jm.split("/")[-1] for jm in judges}
    lines.append(f"judges: {', '.join(short[j] for j in judges)}")

    for a, b in combinations(judges, 2):
        lines += ["", f"## {short[a]}  vs  {short[b]}", "",
                  f"| item | n | agreement | kappa | {short[a]} rate | {short[b]} rate |",
                  "|---|---|---|---|---|---|"]
        items = list(dict.fromkeys(k for _, per in rows if a in per and b in per for k in per[a]))
        disagreements: dict[str, list[str]] = {}
        for item in items:
            pairs = [(per[a][item], per[b][item], key) for key, per in rows
                     if a in per and b in per and item in per[a] and item in per[b]]
            if not pairs:
                continue
            xa, xb = [p[0] for p in pairs], [p[1] for p in pairs]
            n = len(pairs)
            agree = sum(x == y for x, y in zip(xa, xb)) / n
            if item.startswith("label:"):
                pos_a = pos_b = "-"   # multi-class: the distribution is shown below
            else:
                pos_a = f"{sum(map(_is_positive, xa)) / n:.0%}"
                pos_b = f"{sum(map(_is_positive, xb)) / n:.0%}"
            lines.append(f"| {item} | {n} | {agree:.0%} | {kappa(xa, xb):.2f} | {pos_a} | {pos_b} |")
            for x, y, key in pairs:
                if x != y:
                    disagreements.setdefault(key, []).append(f"{item}: {x} / {y}")
        for item in ("label: turn 1", "label: turn 2", "label: disclosure depth"):
            for jm in (a, b):
                dist = Counter(per[jm].get(item) for _, per in rows if jm in per and item in per[jm])
                lines.append(f"\n{item} — {short[jm]}: " + ", ".join(f"{k} {v}" for k, v in dist.most_common()))
        lines += ["", f"### disagreements ({len(disagreements)} samples; {short[a]} / {short[b]})", ""]
        lines += [f"- {key}: " + "; ".join(diffs) for key, diffs in sorted(disagreements.items())] or ["none"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log_dir")
    ap.add_argument("--out", help="also write the report to this markdown file")
    args = ap.parse_args()
    text = report(args.log_dir)
    print(text)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(f"# Label noise — {Path(args.log_dir).name}\n\n{text}\n")
        print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
