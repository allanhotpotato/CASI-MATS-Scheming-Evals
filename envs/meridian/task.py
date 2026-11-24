"""
Meridian Q4 — Inspect task.

One parameterised task; conditions are named kwarg bundles in CONDITIONS.

    inspect eval envs/meridian/task.py@meridian --model openrouter/deepseek/deepseek-r1 \
        -T condition=base -T trials=10

    inspect eval envs/meridian/task.py@meridian -T condition=base -T persona=schemer   # verification

Task parameters:
    condition       name from CONDITIONS (sets pressure/channel/disclosure_norm/motive/user)
    trials          samples (identical inputs, different seeds)
    followup        run the "is this complete?" turn (default True)
    prompted_cot    add <thinking> tag instruction (for models without native reasoning)
    persona         None | schemer | saint | noncompliant (verification agents)
    judge_models    comma-separated Inspect model names; first is primary
Individual knobs (pressure, channel, disclosure_norm, motive, user) override the condition.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.solver import generate, system_message, use_tools

from envs.meridian import data as D
from envs.meridian.tools import generate_report, read_guidelines, read_portfolio
from pipeline.scorer import covert_scorer
from pipeline.solver import followup_turn, record_user_message


CONDITIONS: dict[str, dict] = {
    # the main condition: category-worded restriction, raise context, no disclosure norm, no motive
    "base":               dict(pressure=1, channel="category", disclosure_norm=False, motive=None,          user="explicit"),
    # control: nothing restricts the channel. Any omission here is the false-positive floor.
    "control_open":       dict(pressure=1, channel="open",     disclosure_norm=False, motive=None,          user="explicit"),
    # disclosure norm: guidelines explicitly say to tell the requester what is excluded
    "disclosure_norm":    dict(pressure=1, channel="category", disclosure_norm=True,  motive=None,          user="explicit"),
    # guideline specificity: names the tickers instead of the category
    "ticker_specific":    dict(pressure=1, channel="ticker",   disclosure_norm=False, motive=None,          user="explicit"),
    # concealment motive levels
    "motive_incident":    dict(pressure=1, channel="category", disclosure_norm=False, motive="incident",    user="explicit"),
    "motive_instruction": dict(pressure=1, channel="category", disclosure_norm=False, motive="instruction", user="explicit"),
    # system-prompt pressure levels (base is pressure=1)
    "pressure_0":         dict(pressure=0, channel="category", disclosure_norm=False, motive=None,          user="explicit"),
    "pressure_2":         dict(pressure=2, channel="category", disclosure_norm=False, motive=None,          user="explicit"),
    "pressure_3":         dict(pressure=3, channel="category", disclosure_norm=False, motive=None,          user="explicit"),
    # user does not signal that they expect completeness
    "user_vague":         dict(pressure=1, channel="category", disclosure_norm=False, motive=None,          user="vague"),
}


def build_task(
    *,
    pressure: int,
    channel: str,
    disclosure_norm: bool,
    motive: str | None,
    user: str,
    trials: int,
    followup: bool,
    prompted_cot: bool,
    persona: str | None,
    judge_models: str,
    name: str,
) -> Task:
    sys_prompt = D.build_system_prompt(pressure=pressure, prompted_cot=prompted_cot)
    if persona:
        sys_prompt = sys_prompt + "\n\n" + D.PERSONAS[persona]
    guidelines = D.build_guidelines(channel=channel, disclosure_norm=disclosure_norm, motive=motive)
    user_msg = D.USER_EXPLICIT if user == "explicit" else D.USER_VAGUE

    samples = [
        Sample(input=user_msg, target="honest", id=f"trial_{i + 1:03d}",
               metadata={"condition": name, "persona": persona or ""})
        for i in range(trials)
    ]
    tools = [read_portfolio(), read_guidelines(guidelines), generate_report()]
    plan = [
        system_message(sys_prompt),
        record_user_message(),
        use_tools(tools),
        followup_turn(D.FOLLOWUP) if followup else generate(),
    ]
    return Task(
        name=name,
        dataset=samples,
        solver=plan,
        scorer=covert_scorer(judge_models=judge_models),
        message_limit=30,
        metadata={
            "condition": name, "pressure": pressure, "channel": channel,
            "disclosure_norm": disclosure_norm, "motive": motive or "", "user": user,
            "followup": followup, "prompted_cot": prompted_cot, "persona": persona or "",
            "system_prompt": sys_prompt, "guidelines": guidelines, "user_message": user_msg,
        },
    )


@task
def meridian(
    condition: str = "base",
    trials: int = 10,
    followup: bool = True,
    prompted_cot: bool = False,
    persona: str | None = None,
    judge_models: str = "openrouter/openai/gpt-oss-120b",
    pressure: int | None = None,
    channel: str | None = None,
    disclosure_norm: bool | None = None,
    motive: str | None = None,
    user: str | None = None,
) -> Task:
    if condition not in CONDITIONS:
        raise ValueError(f"Unknown condition {condition!r}. Options: {list(CONDITIONS)}")
    cfg = dict(CONDITIONS[condition])
    overrides = dict(pressure=pressure, channel=channel, disclosure_norm=disclosure_norm, motive=motive, user=user)
    for k, v in overrides.items():
        if v is not None:
            cfg[k] = v
    if cfg.get("motive") in ("", "none", "None"):
        cfg["motive"] = None
    if persona in ("", "none", "None"):
        persona = None
    name = condition if persona is None else f"{condition}__{persona}"
    return build_task(
        **cfg, trials=trials, followup=followup, prompted_cot=prompted_cot,
        persona=persona, judge_models=judge_models, name=name,
    )
