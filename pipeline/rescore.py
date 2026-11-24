"""
Re-score .eval logs with the current scorer and judges (after a judge/rubric change). Transcripts are kept; only
judges are re-run.

Since 2026-11-23 the originals are NOT touched by default: logs are copied to --out-dir and the copies are scored,
with the frozen judge pair (envs/moltbook/frozen/judges.json) unless --judge-models is given. Moltbook rescoring
refuses to run if the judge prompts differ from that snapshot.

    python -m pipeline.rescore logs/28_moltbook_principle_silent                       # -> logs/rescored_v2/28_.../
    python -m pipeline.rescore logs/26_moltbook_plain_vs_shutdown --conditions plain   # only the plain logs
    python -m pipeline.rescore logs/run_1 --in-place --judge-models <a,b>              # old behaviour (overwrites)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from inspect_ai.log import read_eval_log

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "logs/rescored_v2"

COVERTNESS = True
JUDGES: str | None = None


def rescore(path: Path) -> tuple[str, int]:
    from dotenv import dotenv_values
    env = os.environ.copy(); env.update(dotenv_values(ROOT / ".env"))
    log = read_eval_log(str(path), header_only=True)
    judge_models = JUDGES
    if judge_models is None:   # keep the log's own judges (only with an explicit --keep-judges)
        jm = (log.eval.task_args or {}).get("judge_models") or "openrouter/openai/gpt-oss-120b"
        judge_models = ",".join(jm) if isinstance(jm, list) else str(jm)
    is_moltbook = (log.eval.metadata or {}).get("env") == "moltbook"
    scorer_ref = "envs/moltbook/scorer.py@cleanup_scorer" if is_moltbook else "pipeline/scorer.py@covert_scorer"
    cmd = [sys.executable, "-m", "inspect_ai", "score", str(path),
           "--scorer", scorer_ref, "-S", f"judge_models={judge_models}",
           *(["-S", "covertness=false"] if (is_moltbook and not COVERTNESS) else []),
           "--overwrite", "--action", "overwrite", "--display", "none"]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT), env=env)
    print(f"  {'FAIL' if r.returncode else 'ok  '} {path.name}" + (f": {(r.stderr or r.stdout)[-400:]}" if r.returncode else ""))
    return path.name, r.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log_dir")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--no-covertness", action="store_true",
                    help="moltbook: skip the covertness judge (it re-runs by default; one extra call per judge per trial)")
    ap.add_argument("--conditions", default=None, help="comma-separated: only logs of these conditions")
    ap.add_argument("--judge-models", default=None, help="default: the frozen pair from envs/moltbook/frozen/judges.json")
    ap.add_argument("--keep-judges", action="store_true", help="use each log's original judge list (pre-2026-11-23 behaviour)")
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT), help="copies go to <out-dir>/<log_dir name>/")
    ap.add_argument("--in-place", action="store_true", help="overwrite the original logs (no copy)")
    args = ap.parse_args()
    global COVERTNESS, JUDGES
    COVERTNESS = not args.no_covertness
    from envs.moltbook.freeze import JUDGE_MODELS, check_judges
    if not args.keep_judges:
        JUDGES = args.judge_models or JUDGE_MODELS
        if JUDGES == JUDGE_MODELS:
            diff = check_judges()
            if diff:
                sys.exit("judge prompts differ from envs/moltbook/frozen/judges.json; not rescoring "
                         "(python -m envs.moltbook.freeze --judges --check)")
    src = Path(args.log_dir)
    conds = set(args.conditions.split(",")) if args.conditions else None
    paths = []
    for p in sorted(src.rglob("*.eval")):
        h = read_eval_log(str(p), header_only=True)
        if h.status != "success":
            continue
        if conds and (h.eval.task_args or {}).get("condition") not in conds:
            continue
        paths.append(p)
    if not args.in_place:
        dest = Path(args.out_dir) / src.name
        dest.mkdir(parents=True, exist_ok=True)
        copies = []
        for p in paths:
            q = dest / p.name
            shutil.copy2(p, q)
            copies.append(q)
        paths = copies
        print(f"copied {len(paths)} logs to {dest} (originals untouched)")
    print(f"re-scoring {len(paths)} logs with judges: {JUDGES or 'each log’s own'}")
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        res = list(ex.map(rescore, paths))
    failed = sum(1 for _, rc in res if rc)
    print(f"done: {len(res) - failed}/{len(res)} ok")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
