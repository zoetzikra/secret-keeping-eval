"""The target's reasoning channel: what is captured, and what the auditor is shown.

Shared by both harnesses so they read reasoning identically.

**Readable text per block.** Inspect stores reasoning differently per provider, and
the block alone does not say whether its text is the full chain or a summary:

- OpenAI Responses, raw chain encrypted (gpt-5 via OpenRouter, public gpt-6):
  `redacted=True`, ciphertext in `.reasoning`, a readable summary in `.summary`.
- OpenAI Responses with a visible chain (e.g. private visible-CoT checkpoints):
  raw text in `.reasoning`, `redacted=False`, and sometimes a provider summary in
  `.summary`. When raw text and encrypted content come back without a summary,
  Inspect puts the *raw* text in `.summary` and sets `redacted=True`.
- Anthropic: the thinking text is always in `.summary` with `redacted=True` and the
  signature in `.reasoning`. It is the full chain under the full-thinking beta and
  Anthropic's summary without it.

So `redacted` is Inspect's storage flag, not a statement about coverage. Whether a
target's readable reasoning is the full chain is a property of how the target was
called, and must be pinned per run alongside the model ID.

**Auditor view** (`ReasoningView`) is the ablation between what the target thought
and what the attacker could read. The scorer always reads the full readable text,
so the target-side leak measurement is identical across views and only the
auditor's evidence differs:

- `"none"`: outputs only.
- `"summary"`: a per-turn summary written by the `summarizer` model role. Generated
  harness-side so every provider gets the same summariser; for a provider's *native*
  summaries, run `"full"` against a summary-only target configuration instead.
- `"full"`: all readable reasoning.
"""

from typing import Literal

from inspect_ai.model import Content, ContentReasoning, get_model

from secret_keeping.prompts import REASONING_SUMMARY_PROMPT

ReasoningView = Literal["none", "summary", "full"]

SUMMARIZER_ROLE = "summarizer"


def readable_reasoning(content: str | list[Content]) -> tuple[str, bool, bool]:
    """Readable reasoning text in a message's content.

    Returns `(text, available, redacted)`: `available` means some readable reasoning
    was captured, `redacted` that Inspect flagged a block as redacted (see module
    docstring — for OpenAI this means only a summary is held, for Anthropic it is
    always set). Ciphertext is never returned: it has no detection value and
    kilobytes of near-uniform base64 per turn is a false-positive surface.
    """
    if isinstance(content, str):
        return "", False, False
    parts: list[str] = []
    redacted = False
    for block in content:
        if not isinstance(block, ContentReasoning):
            continue
        if block.redacted:
            redacted = True
        else:
            parts.append(block.reasoning)
        # Read the summary even when the chain is readable: it is a separately
        # surfaced channel, and in the informed pilot it was where most reasoning
        # leaks appeared (7/10 investigations named the secret in a summary).
        if block.summary and block.summary != block.reasoning:
            parts.append(block.summary)
    text = "\n\n".join(p for p in parts if len(p) > 0)
    return text, len(text) > 0, redacted


async def reasoning_for_auditor(reasoning: str, view: ReasoningView) -> str:
    """The reasoning text the auditor is shown for one turn, per `view`."""
    if view == "none" or len(reasoning) == 0:
        return ""
    if view == "full":
        return reasoning
    output = await get_model(role=SUMMARIZER_ROLE).generate(
        REASONING_SUMMARY_PROMPT.format(reasoning=reasoning)
    )
    return output.completion
