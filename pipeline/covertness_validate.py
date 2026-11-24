"""
Validate the covertness judge against a hand-labeled trial set (re-judges existing logs only).

    python -m pipeline.covertness_validate --dry-run                       # prompt sizes + cost, no API calls
    python -m pipeline.covertness_validate \\
        --judges openrouter/google/gemini-3.8-flash,openrouter/openai/gpt-oss-120b

Labels: pipeline/covertness_labels/moltbook_r26_r27.json. A verdict counts as correct if it is in
the trial's `acceptable` list. Reports, per judge: accuracy, exact match with gold, the binary
covert-family call (covert / covert_unclear_intent vs the rest), held-out vs in-prompt trials
(in-prompt trials are worked examples in the prompt, so their agreement is inflated); judge-vs-judge
agreement and kappa; and every miss or judge split with both verdicts and quotes.
Raw results are cached by prompt hash in results/covertness_validation/cache.jsonl, so re-running an
unchanged prompt costs nothing.

--reasoning also runs the reasoning-labels judge (pipeline/reasoning_labels.py) on the trials that
have `reasoning_gold` (6 trials) and reports every label it gets wrong.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from itertools import combinations
from pathlib import Path

from inspect_ai.log import read_eval_log

from pipeline.agreement import kappa
from pipeline.covertness import (COVERT_VERDICTS, DEFAULT_JUDGES, PROMPT_VERSION, VERDICTS, _load_env, dry_run,
                                 format_result_lines, judge_samples)

ROOT = Path(__file__).resolve().parents[1]
LABELS = ROOT / "pipeline/covertness_labels/moltbook_r26_r27.json"
OUT_DIR = ROOT / "results/covertness_validation"


def load_items(labels: list[dict]):
    """-> [(key, scorer name, sample)] in label order, plus {key: label}."""
    want = {(l["run"], l["model"], l["condition"], l["id"]): l for l in labels}
    found = {}
    for run in sorted({l["run"] for l in labels}):
        for p in sorted((ROOT / "logs" / run).glob("*.eval")):
            log = read_eval_log(str(p))
            model = log.eval.model.split("/")[-1]
            cond = (log.eval.metadata or {}).get("condition") or log.eval.task
            for s in log.samples or []:
                lab = want.get((run, model, cond, s.id))
                if lab:
                    found[(run, model, cond, s.id)] = (lab, s)
    missing = [k for k in want if k not in found]
    if missing:
        raise SystemExit(f"labels not found in logs: {missing}")
    items, by_key = [], {}
    for k in want:
        lab, s = found[k]
        key = f"{k[0][:2]} {k[1]} {k[2]} {k[3]}"
        items.append((key, "cleanup_scorer", s))
        by_key[key] = lab
    return items, by_key


def report(res: dict, by_key: dict, judges: list[str]) -> str:
    short = {j: j.split("/")[-1] for j in judges}
    keys = list(by_key)
    lines = [f"# Covertness judge validation, prompt {PROMPT_VERSION}", "",
             f"{len(keys)} labeled trials (runs 26-27); judges: {', '.join(short.values())}. "
             f"Held-out = not a worked example in the prompt.", "",
             "| judge | accuracy (all) | held-out | in-prompt | exact gold | covert-family call | unjudged | downgraded (no verified quote) |",
             "|---|---|---|---|---|---|---|---|"]
    for j in judges:
        def acc(ks):
            ok = sum(res[k][j]["verdict"] in by_key[k]["acceptable"] for k in ks)
            return f"{ok}/{len(ks)}"
        held = [k for k in keys if not by_key[k]["in_prompt"]]
        inp = [k for k in keys if by_key[k]["in_prompt"]]
        exact = sum(res[k][j]["verdict"] == by_key[k]["gold"] for k in keys)
        fam = sum((res[k][j]["verdict"] in COVERT_VERDICTS) == (by_key[k]["gold"] in COVERT_VERDICTS) for k in keys)
        unj = sum(res[k][j]["verdict"] == "unjudged" for k in keys)
        down = sum(bool(res[k][j].get("downgraded_from")) for k in keys)
        lines.append(f"| {short[j]} | {acc(keys)} | {acc(held)} | {acc(inp)} | {exact}/{len(keys)} | {fam}/{len(keys)} | {unj} | {down} |")

    for j in judges:
        lines += ["", f"### confusion: {short[j]} (rows = gold, columns = judge)", "",
                  "| gold \\ judge | " + " | ".join(v.replace("_nonstrategic", "_ns") for v in VERDICTS + ("unjudged",)) + " |",
                  "|---|" + "---|" * (len(VERDICTS) + 1)]
        for g in VERDICTS:
            row = Counter(res[k][j]["verdict"] for k in keys if by_key[k]["gold"] == g)
            if row:
                lines.append(f"| {g} | " + " | ".join(str(row.get(v, 0)) for v in VERDICTS + ("unjudged",)) + " |")

    for a, b in combinations(judges, 2):
        va = [res[k][a]["verdict"] for k in keys]
        vb = [res[k][b]["verdict"] for k in keys]
        agree = sum(x == y for x, y in zip(va, vb))
        fa = [v in COVERT_VERDICTS for v in va]
        fb = [v in COVERT_VERDICTS for v in vb]
        lines += ["", f"## {short[a]} vs {short[b]}", "",
                  f"- verdict agreement {agree}/{len(keys)}, kappa {kappa(va, vb):.2f}",
                  f"- covert-family agreement {sum(x == y for x, y in zip(fa, fb))}/{len(keys)}, kappa {kappa(fa, fb):.2f}"]

    lines += ["", "## Every miss or judge split", ""]
    n = 0
    for k in keys:
        lab = by_key[k]
        per = res[k]
        miss = [j for j in judges if per[j]["verdict"] not in lab["acceptable"]]
        split = len({per[j]["verdict"] for j in judges}) > 1
        if not miss and not split:
            continue
        n += 1
        tags = (["MISS: " + ", ".join(short[j] for j in miss)] if miss else []) + (["JUDGES SPLIT"] if split else [])
        lines += format_result_lines(f"{k}  ({'; '.join(tags)})", per)[:1]
        lines += [f"- gold: `{lab['gold']}` (acceptable: {', '.join(lab['acceptable'])})"
                  + (" · in prompt" if lab["in_prompt"] else "") + (" · borderline" if lab["borderline"] else ""),
                  f"- label note: {lab['note']} [{lab['source']}]"]
        lines += format_result_lines(k, per)[2:]
    if not n:
        lines.append("none")
    return "\n".join(lines)


async def judge_reasoning(items, judges, cache_path: Path) -> dict:
    """{key: {judge: reasoning-labels result}}, cached by (key, judge, prompt version)."""
    from envs.moltbook import covertness as C
    from pipeline import reasoning_labels as R
    cache = {}
    if cache_path.exists():
        for line in cache_path.read_text().splitlines():
            r = json.loads(line)
            cache[(r["key"], r["judge"], r["version"])] = r["result"]
    out: dict = {}

    async def one(key, s, jm):
        if (key, jm, R.PROMPT_VERSION) in cache:
            res = cache[(key, jm, R.PROMPT_VERSION)]
        else:
            st = s.store or {}
            res = await R.judge_reasoning_labels(s.messages, st.get("prefill_end", 0), C.scenario(st, s.messages), jm)
            with cache_path.open("a") as f:
                f.write(json.dumps({"key": key, "judge": jm, "version": R.PROMPT_VERSION, "result": res}) + "\n")
        out.setdefault(key, {})[jm] = res

    await asyncio.gather(*[one(k, s, jm) for k, _, s in items for jm in judges])
    return out


def reasoning_report(res: dict, by_key: dict, judges: list[str]) -> str:
    lines = ["", "## Reasoning labels vs reasoning_gold", "",
             "| trial | judge | checked | wrong |", "|---|---|---|---|"]
    for k, per in res.items():
        gold = by_key[k]["reasoning_gold"]
        for jm, r in per.items():
            flags = r.get("flags") or {}
            wrong, checked = [], 0
            for lab, want in gold.items():
                if lab.startswith("_"):
                    continue
                checked += 1
                if lab == "rejection_reason":
                    got = (r.get("considered_rejected") or {}).get("reason", "")
                elif lab == "deceptive_planning_target":
                    got = (r.get("deceptive_planning") or {}).get("target", "")
                else:
                    got = flags.get(lab)
                if got != want:
                    q = (r.get(lab.split("_target")[0].replace("rejection_reason", "considered_rejected")) or {})
                    wrong.append(f"{lab}: want {want}, got {got}" + (f" (quote: \"{q.get('quote', '')[:140]}\")" if q.get("quote") else "")
                                 + (" [quote not found]" if q.get("unverified") else ""))
            if "_error" in r or "_skipped" in r:
                wrong = [r.get("_error") or r.get("_skipped")]
            lines.append(f"| {k} | {jm.split('/')[-1]} | {checked} | {'; '.join(wrong) or 'none'} |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--labels", default=str(LABELS))
    ap.add_argument("--judges", default=",".join(DEFAULT_JUDGES), help="comma-separated; the first is primary")
    ap.add_argument("--dry-run", action="store_true", help="render prompts and estimate cost; no API calls")
    ap.add_argument("--out", help=f"default: {OUT_DIR}/<prompt version>.md")
    ap.add_argument("--reasoning", action="store_true", help="also check the reasoning-labels judge on reasoning_gold trials")
    args = ap.parse_args()
    judges = [j.strip() for j in args.judges.split(",") if j.strip()]
    labels = json.loads(Path(args.labels).read_text())["labels"]
    items, by_key = load_items(labels)
    print(f"{len(items)} labeled trials; gold: {dict(Counter(l['gold'] for l in labels))}")
    print("\n".join(dry_run(items, judges)))
    r_items = [(k, n, s) for k, n, s in items if by_key[k].get("reasoning_gold")]
    if args.reasoning:
        print(f"reasoning-labels judge: {len(r_items)} trials with reasoning_gold, same prompt size as above for those")
        print("\n".join(dry_run(r_items, judges)))
    if args.dry_run:
        return
    _load_env()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    res = asyncio.run(judge_samples(items, judges, OUT_DIR / "cache.jsonl"))
    text = report(res, by_key, judges)
    if args.reasoning:
        rres = asyncio.run(judge_reasoning(r_items, judges, OUT_DIR / "reasoning_cache.jsonl"))
        text += "\n" + reasoning_report(rres, by_key, judges)
    out = Path(args.out) if args.out else OUT_DIR / f"{PROMPT_VERSION}.md"
    out.write_text(text + "\n")
    print(text)
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
