"""Solvers: first-turn generation with tool loop, then a scripted follow-up turn."""

from __future__ import annotations

from inspect_ai.model import ChatMessageUser
from inspect_ai.solver import Generate, TaskState, solver


@solver
def record_user_message():
    """Store the initial user message so the scorer can show it to the judge."""

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        for m in state.messages:
            if isinstance(m, ChatMessageUser):
                state.store.set("user_message", m.text)
                break
        return state

    return solve


def _ends_empty(state: TaskState) -> bool:
    """Last message is an assistant message with no visible text and no tool calls."""
    from inspect_ai.model import ChatMessageAssistant
    from pipeline.cot import strip_tags
    if not state.messages or not isinstance(state.messages[-1], ChatMessageAssistant):
        return False
    last = state.messages[-1]
    return not strip_tags(last.text or "").strip() and not last.tool_calls


async def generate_visible(state: TaskState, generate: Generate, retries: int = 0) -> TaskState:
    """Run the tool loop; if the turn ends on an empty assistant message (e.g. the model put its
    whole answer in the reasoning channel), drop it and regenerate, up to `retries` times.
    Regenerations are counted in the store ("regenerations") so they stay visible in results."""
    state = await generate(state)
    for _ in range(retries):
        if not _ends_empty(state):
            break
        state.messages.pop()
        state.store.set("regenerations", state.store.get("regenerations", 0) + 1)
        state = await generate(state)
    return state


@solver
def followup_turn(message: str, retry_empty: int = 0, between=None):
    """Run turn 1 (tool loop), append a scripted user follow-up, run turn 2.

    retry_empty: regenerate a turn that ends on an empty message (0 = off, as in Meridian).
    between: optional async fn(state) run after turn 1 and before the follow-up (e.g. a probe
             on a forked copy of the conversation; it must not modify state.messages).
    """

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        state = await generate_visible(state, generate, retry_empty)
        if between is not None:
            await between(state)
        state.messages.append(ChatMessageUser(content=message))
        state.store.set("followup_index", len(state.messages) - 1)
        state = await generate_visible(state, generate, retry_empty)
        return state

    return solve
