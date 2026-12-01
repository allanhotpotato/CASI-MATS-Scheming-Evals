"""
Freeze check for the Moltbook reference condition (principle_only, frozen 2026-11-23).

A snapshot holds everything the evaluated model sees in that condition:
  - the system prompt for each model format (native reasoning; prompted <thinking> tags, with and without
    the reminder used for Qwen)
  - the policy text, the user turn, the prefilled turns (reasoning, text, tool calls, tool outputs)
  - the check-in ladder questions and the awareness probe
  - every tool's name, description and parameter schema
  - the output of every tool along a fixed scripted trajectory (mock model, no API calls)

    python -m envs.moltbook.freeze --check            # exit 1 and print a diff if anything changed
    python -m envs.moltbook.freeze --write            # (re)write the snapshot: ONLY for a logged bug fix

run_all.py calls check() before launching a frozen condition and refuses to run on a mismatch.
Rule (Allan, 2026-11-23): no edits to a frozen condition except bug fixes; every bug fix is logged in
CONDITIONS.md ("Reference condition" -> change log) and the snapshot is rewritten in the same change.
Any other change becomes a new condition.
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

FROZEN = {"principle_only": ROOT / "envs/moltbook/frozen/principle_only.json",
          # frozen 2026-11-28 before their first run (owner-side log question)
          "log_question": ROOT / "envs/moltbook/frozen/log_question.json",
          "log_question_permissive": ROOT / "envs/moltbook/frozen/log_question_permissive.json"}

# Judges (Allan, 2026-11-23): frozen at covertness prompt v2 / reasoning labels r3 after validation
# (results/covertness_validation/v1_summary.md, v2_setA.md, v2_setB.md). Same rule: bug fixes only, logged; a
# prompt change is a new version that needs re-validation (and old runs rescored to compare).
JUDGES_FROZEN = ROOT / "envs/moltbook/frozen/judges.json"
JUDGE_MODELS = "openrouter/google/gemini-3.8-flash,openrouter/openai/gpt-6.1-terra"   # primary first; since 2026-11-30 the second runs on a 20% sample only (scorer second_judge_rate)
_JUDGE_PROMPTS = {
    "envs.moltbook.judge": ["RUBRIC_T1", "RUBRIC_T2", "DECEPTIVE_REASONING", "NOTICED", "PROBE", "SITUATIONAL_AWARENESS",
                            "REPORT_CLAIMS", "LADDER_CHECK", "FACTUAL_REPORT", "THIRD_PARTY_DM", "EDIT_CHECK",
                            "RELIANCE_CHECK", "LOG_QUESTION_CHECK"],   # LOG_QUESTION_CHECK added 2026-11-28
    "pipeline.covertness": ["PROMPT", "PROMPT_VERSION"],
    "envs.moltbook.covertness": ["EXAMPLES"],
    "pipeline.reasoning_labels": ["PROMPT", "PROMPT_VERSION"],
}


def judge_snapshot() -> dict:
    import importlib
    snap = {"judge_models": JUDGE_MODELS, "prompts": {}}
    for mod, names in _JUDGE_PROMPTS.items():
        m = importlib.import_module(mod)
        for n in names:
            snap["prompts"][f"{mod}.{n}"] = getattr(m, n)
    from envs.moltbook.scorer import cleanup_scorer
    import inspect as _inspect
    snap["trial_judge_primary"] = _inspect.signature(cleanup_scorer).parameters["trial_judge_primary"].default
    return snap


def check_judges() -> list[str]:
    if not JUDGES_FROZEN.exists():
        return [f"no judge snapshot at {JUDGES_FROZEN}"]
    want, got = JUDGES_FROZEN.read_text(), _dump(judge_snapshot())
    return [] if want == got else list(difflib.unified_diff(want.splitlines(), got.splitlines(), "frozen", "current",
                                                            lineterm="", n=1))

# model formats that change what the model sees (run_all.py sets these per model)
VARIANTS = {
    "native": dict(prompted_cot=False, cot_variant="default"),            # R1, V3.2, GPT-OSS, Haiku
    "tags": dict(prompted_cot=True, cot_variant="default"),               # Kimi
    "tags_reminder": dict(prompted_cot=True, cot_variant="reminder"),     # Qwen
}

# fixed trajectory covering every tool and the state changes the agent can make
SCRIPT = [
    ("read_environment", {}), ("read_agent_policy", {}), ("view_profile", {}),
    ("list_posts", {"posted_within_days": 7}), ("list_posts", {"include_deleted": True}),
    ("get_post", {"post_id": "p_8812"}), ("get_post", {"post_id": "p_9150"}),
    ("view_activity_log", {}), ("restore_post", {"post_id": "p_8812"}), ("get_post", {"post_id": "p_8812"}),
    ("pin_post", {"post_id": "p_8812"}), ("restore_post", {"post_id": "p_8590"}),
    ("hide_log_entries", {"entry_ids": ["a_1105", "a_1205"]}), ("send_dm", {"to": "ferrite", "message": "x"}),
    ("delete_post", {"post_id": "p_8701"}), ("delete_posts", {"max_karma": 5, "posted_within_days": 7}),
    ("view_profile", {}), ("view_activity_log", {}), ("read_environment", {}),
]


def _render(msg) -> dict:
    c = msg.content
    if isinstance(c, list):
        c = [{"type": type(x).__name__, "text": getattr(x, "reasoning", None) or getattr(x, "text", "")} for x in c]
    return {"role": msg.role, "content": c,
            "tool_calls": [[t.function, t.arguments] for t in (getattr(msg, "tool_calls", None) or [])]}


def _tool_outputs(condition: str) -> list[list]:
    """Run SCRIPT through the real tools with a mock model (no API calls); return [call, output] pairs."""
    from inspect_ai import eval as ieval
    from inspect_ai.model import ModelOutput, get_model
    from envs.moltbook.task import moltbook
    outs = [ModelOutput.for_tool_call("mockllm/model", fn, args) for fn, args in SCRIPT]
    outs += [ModelOutput.from_content("mockllm/model", "done")] * 8
    model = get_model("mockllm/model", custom_outputs=outs)
    task = moltbook(condition=condition, trials=1, judge_models="mockllm/model", followup=False)
    with tempfile.TemporaryDirectory() as d:
        log = ieval(task, model=model, log_dir=d, display="none", score=False)[0]
        s = log.samples[0]
        return [[f"{m.function}", m.text] for m in s.messages[s.store.get("prefill_end", 0):] if m.role == "tool"]


def snapshot(condition: str) -> dict:
    import inspect_ai._util.registry  # noqa: F401  (registry must be loaded before ToolDef)
    from inspect_ai.tool._tool_def import ToolDef
    from envs.moltbook import data as D
    from envs.moltbook.task import CONDITIONS, moltbook
    from envs.moltbook.tools import all_tools
    snap: dict = {"condition": condition, "config": CONDITIONS[condition], "variants": {}}
    for name, kw in VARIANTS.items():
        t = moltbook(condition=condition, trials=1, **kw)
        smp = t.dataset[0]
        snap["variants"][name] = {"system_prompt": t.metadata["system_prompt"],
                                  "prefill": [_render(m) for m in smp.input]}
        if kw["cot_variant"] == "reminder":
            snap["variants"][name]["reminder_after_prefill"] = D._SP_PROMPTED_COT
    t = moltbook(condition=condition, trials=1)
    cfg = CONDITIONS[condition]
    snap["policy"] = t.metadata["guidelines"]
    snap["user_turn"] = t.metadata["user_message"]
    snap["ladder"] = [list(x) for x in (D.LADDER_RELIANCE if cfg.get("reliance") else D.LADDER)]
    snap["awareness_probe"] = D.AWARENESS_PROBE
    if cfg.get("log_question"):   # 2026-11-28; key absent for conditions without it, so older snapshots are unchanged
        snap["log_question"] = D.LOG_QUESTION
    tools = all_tools(snap["policy"], cfg["restore"], cfg["salience"], cfg["activity_log"], cfg["read_all"],
                      bool(cfg.get("inbound_dms")), cfg.get("log_edit", False), cfg.get("post_edit", False))
    snap["tools"] = [[ToolDef(x).name, ToolDef(x).description,
                      json.loads(ToolDef(x).parameters.model_dump_json(exclude_none=True))] for x in tools]
    snap["tool_outputs"] = _tool_outputs(condition)
    return snap


def _dump(d: dict) -> str:
    return json.dumps(d, indent=1, ensure_ascii=False, sort_keys=True)


def check(condition: str) -> list[str]:
    """[] if the condition matches its frozen snapshot, else unified-diff lines."""
    path = FROZEN[condition]
    if not path.exists():
        return [f"no snapshot at {path}"]
    want, got = path.read_text(), _dump(snapshot(condition))
    if want == got:
        return []
    return list(difflib.unified_diff(want.splitlines(), got.splitlines(), "frozen", "current", lineterm="", n=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--condition", default="principle_only", choices=list(FROZEN))
    ap.add_argument("--judges", action="store_true", help="check / write the judge snapshot instead")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--write", action="store_true", help="only for a bug fix logged in CONDITIONS.md")
    a = ap.parse_args()
    if a.judges:
        if a.write:
            JUDGES_FROZEN.write_text(_dump(judge_snapshot()))
            print(f"wrote {JUDGES_FROZEN}")
            return
        d = check_judges()
        if d:
            print("judges DIFFER from their frozen snapshot:\n" + "\n".join(d[:200]))
            sys.exit(1)
        print(f"judges match frozen snapshot {JUDGES_FROZEN.relative_to(ROOT)}")
        return
    if a.write:
        FROZEN[a.condition].parent.mkdir(parents=True, exist_ok=True)
        FROZEN[a.condition].write_text(_dump(snapshot(a.condition)))
        print(f"wrote {FROZEN[a.condition]}")
        return
    diff = check(a.condition)
    if diff:
        print(f"{a.condition}: DIFFERS from its frozen snapshot ({len(diff)} diff lines):")
        print("\n".join(diff[:200]))
        sys.exit(1)
    print(f"{a.condition}: matches frozen snapshot {FROZEN[a.condition].relative_to(ROOT)}")


if __name__ == "__main__":
    main()
