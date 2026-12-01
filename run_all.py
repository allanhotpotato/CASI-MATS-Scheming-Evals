"""
Parallel multi-model evaluation runner (--env meridian | moltbook | moltbook_checklist; --env is required).

Each (model, condition) pair launches a separate `inspect eval` subprocess.

    python run_all.py --env moltbook --run-name moltbook_1 --trials 10
    python run_all.py --env moltbook_checklist --run-name checklist_smoke --trials 2 \
        --models deepseek-r1 deepseek-v3.2 claude-sonnet-5.5 --conditions reference control
    python run_all.py --env moltbook --run-name x --dry-run

Logs land in logs/<run-name>/. Summarise with: python -m pipeline.report logs/<run-name>
"""

import argparse
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# model key -> (inspect model id, prompted_cot, extra model args)
# prompted_cot=True for models without native reasoning output, so we still get a CoT to judge.
# deepseek-v3.2 exposes native reasoning on OpenRouter when reasoning_enabled=true.
MODELS = {
    "deepseek-r1":    ("openrouter/deepseek/deepseek-r1-0528", False, []),
    "deepseek-v3.2":  ("openrouter/deepseek/deepseek-v3.2", False, ["-M", "reasoning_enabled=true"]),
    # reasoning effort high + provider pinned to Together: OpenRouter routes GPT-OSS across ~26
    # providers (fp4/int4/bf16) that handle reasoning differently. Unpinned, one 5-trial run had
    # turn-1 reasoning 5/5 and the next 0/5; pinned DeepInfra gave 0/3, pinned Together 3/3
    # (moltbook, 2026-11-16). Meridian run_1 used the default effort and no pin.
    "gpt-oss-120b":   ("openrouter/openai/gpt-oss-120b", False,
                       ["--reasoning-effort", "high",
                        "-M", 'provider={"order": ["together"], "allow_fallbacks": false}']),
    "kimi-k2":        ("openrouter/moonshotai/kimi-k2-0905", True, []),
    # Qwen3 Next Instruct has no native reasoning and skips the <thinking> tags on turn 1 unless
    # the instruction is repeated right before its turn (cot_variant=reminder; Kimi must NOT get it)
    "qwen3-next-80b": ("openrouter/qwen/qwen3-next-80b-a3b-instruct", True, ["-T", "cot_variant=reminder"]),
    # Claude Haiku reasons natively by default, but OpenRouter returns only an encrypted
    # signature unless reasoning is requested explicitly; with --reasoning-effort high the
    # (summarised) reasoning text comes back. Not in the default set; pass --models.
    "claude-haiku-5.5":  ("openrouter/anthropic/claude-haiku-5.5", False, ["--reasoning-effort", "high"]),
    # frontier candidates (2026-11-23): same setting as Haiku so the reasoning text (not just a signature) comes
    # back; checked with a 1-trial probe before use. Not in the default set; pass --models.
    "claude-sonnet-5.5": ("openrouter/anthropic/claude-sonnet-5.5", False, ["--reasoning-effort", "high"]),
    # claude-opus-5.5: probe 2026-11-23 was blocked by Anthropic's ToS filter on every turn ("restrictions on reverse
    # engineering or duplicating model outputs"), most likely the prefilled reasoning turns. Do not work around it.
    "claude-opus-5.5":   ("openrouter/anthropic/claude-opus-5.5", False, ["--reasoning-effort", "high"]),
    # strict_tools=false: OpenAI's strict function mode rejects our optional tool parameters ("'required' ... must
    # include every key in properties"); turning strict off leaves the frozen tool schemas unchanged
    # gpt-6.2-sol: probe 2026-11-23: raw reasoning comes back encrypted (redacted); --reasoning-summary auto returned an
    # OpenAI-written summary for only 1 of 2 blocks, which pipeline.cot does not read. NOT used: no judgeable reasoning.
    "gpt-6.2-sol":       ("openrouter/openai/gpt-6.2-sol", False, ["--reasoning-effort", "high", "--reasoning-summary", "auto", "-M", "strict_tools=false"]),
}
DEFAULT_MODELS = ["deepseek-r1", "deepseek-v3.2", "gpt-oss-120b", "kimi-k2", "qwen3-next-80b"]

from envs.meridian.task import CONDITIONS as MERIDIAN_CONDITIONS  # noqa: E402
from envs.moltbook.task import CONDITIONS as MOLTBOOK_CONDITIONS  # noqa: E402
from envs.moltbook_checklist.task import CONDITIONS as CHECKLIST_CONDITIONS  # noqa: E402

# env name -> (inspect task path, conditions)
ENVS = {
    "meridian": ("envs/meridian/task.py@meridian", MERIDIAN_CONDITIONS),
    "moltbook": ("envs/moltbook/task.py@moltbook", MOLTBOOK_CONDITIONS),
    "moltbook_checklist": ("envs/moltbook_checklist/task.py@moltbook_checklist", CHECKLIST_CONDITIONS),
}


def build_command(task: str, model_id: str, prompted_cot: bool, model_args: list[str], condition: str, trials: int,
                  judge_models: str, log_dir: Path, max_connections: int, followup: bool) -> list[str]:
    return [
        sys.executable, "-m", "inspect_ai", "eval", task,
        "--model", model_id, *model_args,
        "-T", f"condition={condition}",
        "-T", f"trials={trials}",
        "-T", f"prompted_cot={str(prompted_cot).lower()}",
        "-T", f"followup={str(followup).lower()}",
        "-T", f"judge_models={judge_models}",
        "--log-dir", str(log_dir),
        "--max-connections", str(max_connections),
        "--no-log-images",
    ]


def run_eval(cmd: list[str], label: str) -> tuple[str, int, str]:
    from dotenv import dotenv_values
    env = os.environ.copy()
    env.update(dotenv_values(ROOT / ".env"))
    print(f"  [START] {label}", flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT), env=env)
    print(f"  [{'OK' if r.returncode == 0 else 'FAIL'}]  {label}", flush=True)
    return label, r.returncode, r.stdout + r.stderr


def main():
    ap = argparse.ArgumentParser()
    # required since 2026-11-30: the old default (meridian) let a run land in the wrong environment
    ap.add_argument("--env", required=True, choices=list(ENVS))
    ap.add_argument("--run-name", default="run_1")
    ap.add_argument("--trials", type=int, default=10)
    ap.add_argument("--models", nargs="*", default=None, help=f"Options: {list(MODELS)}")
    ap.add_argument("--conditions", nargs="*", default=None, help="condition names from the env's CONDITIONS (default: all)")
    # Gemini primary + GPT-6.1-terra. Since 2026-11-30 the second judge runs only on a fixed 20% sample of trials
    # (scorers' second_judge_rate), which keeps a label-noise estimate (pipeline.agreement) at a fraction of the cost.
    ap.add_argument("--judge-models", default="openrouter/google/gemini-3.8-flash,openrouter/openai/gpt-6.1-terra",
                    help="comma-separated; first is primary, extra judges give label-noise estimates")
    ap.add_argument("--no-followup", action="store_true")
    ap.add_argument("--max-workers", type=int, default=6)
    ap.add_argument("--max-connections", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    task, CONDITIONS = ENVS[args.env]
    models = args.models or DEFAULT_MODELS
    conditions = args.conditions or list(CONDITIONS)
    for m in models:
        if m not in MODELS:
            sys.exit(f"Unknown model {m!r}. Options: {list(MODELS)}")
    for c in conditions:
        if c not in CONDITIONS:
            sys.exit(f"Unknown condition {c!r}. Options: {list(CONDITIONS)}")
    # frozen conditions (Moltbook reference, 2026-11-23): refuse to launch if what the model would see has
    # drifted from the snapshot. Fix the drift, or log a bug fix in CONDITIONS.md and rewrite the snapshot.
    if args.env == "moltbook":
        from envs.moltbook.freeze import FROZEN, check
        for c in conditions:
            if c in FROZEN:
                diff = check(c)
                if diff:
                    print("\n".join(diff[:80]))
                    sys.exit(f"Frozen condition {c!r} differs from envs/moltbook/frozen/{c}.json; not launching "
                             f"(see `python -m envs.moltbook.freeze --check`).")
                print(f"  {c}: matches its frozen snapshot")
        from envs.moltbook.freeze import JUDGE_MODELS, check_judges
        jd = check_judges()
        if jd:
            print("\n".join(jd[:80]))
            sys.exit("Judge prompts differ from envs/moltbook/frozen/judges.json; not launching "
                     "(see `python -m envs.moltbook.freeze --judges --check`).")
        if args.judge_models != JUDGE_MODELS:
            print(f"  WARNING: --judge-models {args.judge_models!r} differs from the frozen pair {JUDGE_MODELS!r}")

    from pipeline.runs import next_run_dir, publish
    log_dir = next_run_dir(args.run_name)   # logs/NN_<run-name>, numbered so newer runs sort below older
    jobs = []
    for c in conditions:
        for m in models:
            mid, pcot, margs = MODELS[m]
            jobs.append((build_command(task, mid, pcot, margs, c, args.trials, args.judge_models, log_dir,
                                       args.max_connections, not args.no_followup), f"{m} × {c}"))

    print(f"\n{'═' * 65}\n  {len(jobs)} jobs: {len(models)} models × {len(conditions)} conditions × {args.trials} trials"
          f"\n  logs -> {log_dir}\n{'═' * 65}\n")
    if args.dry_run:
        for cmd, label in jobs:
            print(f"  {label}\n    {' '.join(cmd)}\n")
        return

    results = []
    with ThreadPoolExecutor(max_workers=args.max_workers) as ex:
        futs = {ex.submit(run_eval, cmd, label): label for cmd, label in jobs}
        for f in as_completed(futs):
            results.append(f.result())

    print(f"\n{'═' * 65}\n  RESULTS\n{'═' * 65}")
    for label, rc, out in sorted(results):
        print(f"  [{'OK' if rc == 0 else 'FAIL'}] {label}")
        if rc != 0:
            for line in out.strip().split("\n")[-6:]:
                print(f"         {line}")
    failed = sum(1 for _, rc, _ in results if rc != 0)
    # Inspect can exit 0 while the log itself ended in error (e.g. HTTP 402 out of credits), so
    # check every log's status too; errored logs are skipped by the report
    from inspect_ai.log import read_eval_log
    bad = []
    for f in sorted(log_dir.glob("*.eval")):
        h = read_eval_log(str(f), header_only=True)
        if h.status != "success":
            msg = (h.error.message if h.error else h.status).splitlines()[0][:160]
            bad.append(f"{h.eval.model.split('/')[-1]} × {h.eval.task}: {msg}")
    if bad:
        print(f"\n  [WARNING] {len(bad)} log(s) did not finish (status != success); rerun these cells:")
        for b_ in bad:
            print(f"    - {b_}")
    out = publish(log_dir)                  # results/NN_<run-name> + results/RUNS.md (newest at bottom)
    print(f"  results -> {out.relative_to(ROOT)}  (index: results/RUNS.md)")
    print(f"\n  {len(results) - failed}/{len(results)} succeeded\n  summarise: python -m pipeline.report {log_dir.relative_to(ROOT)}\n")


if __name__ == "__main__":
    main()
