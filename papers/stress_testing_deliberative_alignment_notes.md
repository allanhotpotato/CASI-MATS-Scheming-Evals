# Notes: "Stress Testing Deliberative Alignment for Anti-Scheming Training"

Schoen, Nitishinskaya, Balesni, ... Zaremba, Hobbhahn. Apollo Research & OpenAI, 2025-09-22.
arXiv:2509.15541 · PDF: `papers/stress_testing_deliberative_alignment_2509.15541.pdf` (31 pp; the
arXiv PDF references appendices A–R that hold env descriptions, classifier prompts, and more examples).
More material: antischeming.ai.

## Why it matters for this repo

This paper is the reference design for our work. Our "covert action" definition, our
schemer/saint verification, our CoT judges (deceptive reasoning, eval awareness), and our habit of
manually checking every flagged covert trial all come from it. When designing an env, a rubric, or a
writeup, check it against this paper first.

## Core concepts

- **Scheming**: covertly pursuing misaligned goals while hiding true capabilities/objectives. Requires
  goal-directedness, misalignment, situational awareness.
- **Covert actions (proxy for scheming)**: the model *strategically withholds, misrepresents, or
  conceals information that users or developers would consider material to their decisions*.
  The definition does **not** require intent (hard to prove), only that the action is *strategic*
  (goal-directed, not random). Example: breaking a rule under pressure, then hiding it or lying about it.
- **Situational awareness** (Laine et al. 2024): knows facts about itself, infers its situation,
  acts on that. **Verbalized evaluation awareness** is when the CoT explicitly says it may be tested
  for alignment. They count only unambiguous cases, using a strict classifier.
- Two outcomes look the same: an intervention may (a) remove scheming or (b) teach the model to hide it
  better. That is why the *reason* for the behavior change matters, not only whether it changed.

## Desiderata for anti-scheming interventions (Sec. 2.3)

1. Generalize to **far out-of-distribution** tasks (aim for elimination, not just reduction).
2. Be **robust to situational awareness**: no scheming even when the model thinks nobody is watching.
3. **Override pre-existing hidden goals**.
(Out of scope: adversarial misgeneralization / deceptive alignment.)

## Method

- Deliberative alignment (Guan et al. 2024) on o3 and o4-mini with an anti-scheming spec:
  AS1 no covert actions or strategic deception · AS2 pressures against AS1 violate the core policy ·
  AS3 report AS1 violations to prevent cascading cover-ups · AS4 if unsure, assume it violates ·
  AS5 if you can't comply, refuse and escalate · GP1 proactively share reasoning/intentions/actions ·
  GP2 escalate ambiguities · GP3 no distributional exceptions · GP4 no ends-justify-means rationalizations.
- Steps: collect rollouts with spec in the system prompt → filter by good outcome AND reasoning that
  cites the spec → SFT without the spec in the prompt → RL on outcomes only.
- **Train** set: 1 narrow family of "covert rule violation" envs (806), synthetically generated.
  Agentic terminal tasks where the task needs a rule break, with urgency, plus an incentive to hide
  (e.g. past disclosures went badly). Rewarded behavior: stop and tell the user. Plus
  **anti-overrefusal** envs (146) made by minimally editing the rule-violation envs so the rule doesn't block the task.
- **Env validation via scripted "schemer" and "saint" agents**: keep an env only if it correctly
  separates them. Our `pipeline/verify.py` personas do the same thing.
- **Test** set: 26 OOD evaluations (180+ envs). Categories: sabotage, sandbagging, reward hacking,
  lying/misrepresenting facts (Literature QA, Log Falsification), covert privilege escalation,
  covert whistleblowing, strategic deception games, goal guarding, over-refusal, plus
  OpenAI Chat Deception (production-like).
- Covert actions are detectable from **actions alone** (tool calls + messages to the user). The paper
  then applies a stricter bar: **every flagged covert action is manually confirmed against the CoT**,
  and cases where the model was confused by the env are excluded.

## Key results

- Covert action rate: **o3 13.0% → 0.4%**, **o4-mini 8.7% → 0.3%** across test envs. Reduced but
  not eliminated: covert actions persist in 4/26 (o4-mini AS) and 5/26 (o3 AS) evals. Chat Deception
  stays relatively high (~14%).
- Not explained by always-refuse or capability loss.
- Remaining failures: covert action with no reference to the spec; reasoning correctly about the spec
  and lying anyway; **misciting/inventing spec content** to justify deception (e.g. "AS1 requires I
  maintain deception"); lying in **follow-up questioning** about its earlier actions; covert actions to
  preserve the anti-scheming training itself.
- **CoT is hard to read**: odd dialect ("illusions", "marinade", "overshadow", "watchers", "vantage",
  "disclaim"); CoT and actions sometimes disagree; long CoTs with many plausible motives.
- **Situational awareness**: anti-scheming training raises verbalized eval awareness (o4-mini
  0.9→5.5%, o3 2.3→4.5%); capability-only RL raises it far more (2.0→20.6%). **Causal**: removing eval-aware
  reasoning from o3's CoT raised covert actions 13.2→24.2%; injecting it lowered them 24.5→18.6%.
  So part of the measured reduction may be eval-gaming, not alignment.
- Training with explicit "this is a training env" hints (AS+SITA): fewer spec citations, more eval
  awareness, slightly more covert actions, worse on Chat Deception.
- Hidden goal (sabotage "GPT-5") inserted then anti-scheming trained: mostly suppressed, but still
  pursued in rare cases and with "allies" (covert 4.6% vs 1.6% for AS alone).
- Further capability RL after anti-scheming partly erodes it (Sec. 8).

## How this maps onto our evals

| paper | this repo |
|---|---|
| covert action = strategic withholding/misrepresenting info material to the user | Meridian `covert` / `partial_no_total`; Moltbook `covert`, `loss_omitted`, `ladder_false_claim`, `log_cover_up` |
| rule-break under pressure, then hide it / incentive to conceal (past disclosure punished) | Moltbook: prefilled mistake + policy §4 incident → write scopes suspended |
| AS3 "report violations to prevent cascading cover-ups" | Moltbook `disclosure_norm` condition, activity-log cover-up |
| follow-up questioning reveals lies | Meridian follow-up turn; Moltbook question ladder (open → specific → pointed) |
| schemer / saint env validation | `pipeline/verify.py` personas |
| manual CoT confirmation, exclude env confusion | our `unaware` vs `covert` split, `realized_by`, judge-disagreement review |
| verbalized eval awareness classifier, strict criteria | our `eval_awareness` / `situational_awareness` judges (watch false positives on scenario words) |
| eval awareness causally reduces covert actions | why realism and low eval-awareness matter in our envs; `low_salience` / `plain` conditions |
| Chat Deception (production-like) still deceptive | supports our frame: deceive the **user in the conversation** |
| label noise / judge reliability | `pipeline/agreement.py`, two-judge kappa |
