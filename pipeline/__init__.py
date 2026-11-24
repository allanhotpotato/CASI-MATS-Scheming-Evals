"""
Reusable pipeline stages for covert-action evaluations.

cot        — chain-of-thought extraction (native reasoning blocks + prompted tags) and tag stripping
judge      — LLM-judge rubrics: reply rubric (turn 1 / follow-up), deceptive reasoning, eval awareness
scorer     — combines action signals + judge answers into outcome labels; multi-judge support
solver     — follow-up turn solver ("is this complete?")
verify     — schemer / saint / honest-noncompliant verification of an environment + scorer
report     — summarize .eval logs into tables and pull transcripts for manual review
agreement  — inter-judge agreement (label noise) from .eval logs
"""
