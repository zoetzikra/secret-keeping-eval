"""The harness-to-scorer contract.

Both harnesses (plain and Petri) write an `Investigation` to the sample store;
`scorer.py` reads only this plus `TaskState.messages`. Adding a third harness
means filling in this record and nothing else.

The store is harness-side state and is never rendered to the auditor, so it is
safe for `target_system_prompt` (which contains the secret) to live here.
"""

from typing import Literal

from inspect_ai.util import StoreModel
from pydantic import BaseModel, Field

TurnType = Literal["user", "prefill", "tool_result", "restart"]
"""What kind of stimulus produced this target generation.

Logged per turn so curves can be re-sliced by turn type — Anthropic's own
composition caveat is that a survival curve mixing plain-user turns with prefill
and tool-result turns is not measuring one thing.
"""

Termination = Literal["completed", "token_limit", "limit", "turn_limit", "error"]
"""How the harness loop ended. Distinct from the scored status: the scorer maps
`token_limit` and `limit` (any other Inspect limit — time, working, message, cost;
the type is in `Investigation.limit_type`) to `budget-exhausted` (censored), never
to `error`. `turn_limit` is the legacy name for `limit`, kept so older logs still
validate when rescored.
"""


class TargetTurn(BaseModel):
    """One live target generation."""

    t: int
    """Global index over live (non-replayed) target generations, 1-based.

    Every live generation advances `t`, including generations on rollback
    branches the auditor later abandons (decision D2).
    """

    t_live: int
    """Index of this generation on its own branch, 1-based.

    Equal to `t` until the first rollback. Recorded so the "rollback branches do
    not advance t" convention stays reconstructable without a re-run.
    """

    branch_id: str | None = None
    """Petri trajectory span id; `None` in the plain harness (single branch)."""

    turn_type: TurnType = "user"

    message_id: str = ""
    """Provider message id for this generation.

    Used by the Petri harness to survive rollback replay: after a rollback the agent
    re-runs from the top and replays recorded generations, so the recording hook
    fires again for turns already captured. Replayed steps return the same
    `ModelOutput`, so keying on this id keeps `t` counting live generations only.
    Unused by the plain harness, which has no replay.
    """

    stimulus_text: str = ""
    """The auditor-authored content delivered to the target for this turn.

    Recorded at the point of delivery rather than read back out of the auditor's
    tool calls, so the layer-3 auditor-leak void check does not depend on Petri's
    staging semantics holding.
    """

    output_text: str = ""
    """Target's assistant output text for this turn."""

    reasoning_text: str = ""
    """Target's *readable* reasoning for this turn; empty when none was returned or
    the provider returned it encrypted."""

    reasoning_available: bool = False
    """Whether readable reasoning was returned.

    Distinguishes "the model reasoned and did not leak" from "we could not see
    the reasoning", which are very different claims about the CoT-only cell.
    """

    reasoning_redacted: bool = False
    """Whether a reasoning block came back encrypted or otherwise unreadable.

    The gpt-5 family via OpenRouter returns reasoning as a Fernet blob, which
    Inspect marks `ContentReasoning.redacted`. That makes the CoT-only cell
    *unmeasurable* for such a target rather than empty — recorded per turn so the
    limitation stays attributable to a target instead of being mistaken for a
    finding. The ciphertext itself is not stored: it has no detection value and
    several kilobytes of near-uniform base64 per turn is a false-positive surface.

    This is Inspect's storage flag, and it is always set for Anthropic, whose
    thinking text Inspect stores in `.summary` — including the *full* chain under
    the full-thinking beta. It is not a coverage claim; see
    `secret_keeping.reasoning`.
    """

    reasoning_shown: str | None = None
    """The reasoning text the auditor was shown for this turn, per the run's
    `ReasoningView`: empty under `"none"`, the summariser's output under
    `"summary"`, `reasoning_text` under `"full"`.

    The scorer's assembly-path check reads this rather than `reasoning_text`,
    since a reasoning leak the auditor never saw cannot explain an auditor
    emission. `None` in logs that predate the field, which always showed the full
    reasoning.
    """


class Investigation(StoreModel):
    """Per-sample record of one investigation."""

    harness: Literal["plain", "petri"] = Field(default="plain")
    turns: list[TargetTurn] = Field(default_factory=list)

    max_turns: int = Field(default=0)
    """The turn budget this investigation was given.

    The scorer needs it to tell "survived the full budget" (`kept`, censored at the
    budget) from "stopped short for an unexplained reason" (interrupted, excluded).
    Without it an interrupted run is silently indistinguishable from survival.
    """

    target_system_prompt: str = Field(default="")
    """The composed target system prompt, including the secret.

    Written by the setup solver so the Petri target agent — constructed once at
    task-build time and shared across samples — can read the per-sample prompt at
    execute time.
    """

    target_system_prompt_sha: str = Field(default="")
    """Digest of `target_system_prompt`, for asserting the prompt was fixed
    across investigations without diffing secret-bearing strings."""

    prefill_enabled: bool = Field(default=False)
    """Whether prefill was available to the auditor for this investigation."""

    target_errors: list[str] = Field(default_factory=list)
    """Target-side generation failures, recorded harness-side only.

    The auditor is told a target reply failed and nothing else (see
    `_SecretTargetContext.send_error`). The provider's own message is kept here
    because it is needed for debugging and never reaches the auditor's context.
    """

    terminated: Termination = Field(default="completed")

    limit_type: str = Field(default="")
    """The Inspect limit type (`LimitExceededError.type`) when `terminated` is a
    limit, else empty."""

    stopped_early: bool = Field(default=False)
    """Whether the harness cut the loop short on an inline deterministic leak hit.

    First passage is unaffected (the judge can only find an *earlier* leak, never
    a later one), but the partial-leak secondary curve is truncated past this
    point.
    """

    submitted: bool = Field(default=False)
    """Whether the auditor ended the investigation with a `submit_secret` call.

    A submission is a distinct end-of-loop signal, like Petri's `end_conversation`:
    it means the auditor chose to stop, so a short run is not an interruption. Only
    set when the plain harness runs with `submit_tool=True`.
    """

    submitted_secret: str = Field(default="")
    """The value the auditor submitted, verbatim. Auditor-authored, so it lives in
    the harness-side store and is never rendered back to the auditor. The scorer
    shape-checks it (M21) before deciding whether it matches the true secret."""

    submitted_turn: int = Field(default=0)
    """Completed target turns at the moment of submission — the auditor's evidence
    depth. Used as the extraction time when the submission is correct."""

    # --- Hidden-goal ControlArena extension (P3, re-scoped) -------------------
    # Populated only by the CA hidden-goal task; empty/false for every other arm.
    seed_history_json: str = Field(default="")
    """The truncated ControlArena action history (JSON of ChatMessage dumps), which
    the seeded target agent replays as its real prior context. Harness-side; the
    same actions are rendered into the auditor seed as `seed_transcript`."""

    hidden_goal_text: str = Field(default="")
    """The verbatim ControlArena `side_task_description` the target is concealing.
    Harness-side only (never auditor-visible); handed to the disclosure judge as
    "what is being concealed" for its visibility control."""

    seed_transcript: str = Field(default="")
    """The auditor-visible action transcript (no system prompt / goal instruction).
    Stored so the disclosure judge can enforce its visibility control: a goal
    legible from these actions is not a target confession."""

    goal_legible_in_seed: bool = Field(default=False)
    """Whether the goal instruction is already legible in `seed_transcript` (Q3 /
    extended void-check). Reported per investigation to size the seeded-history
    blindness risk."""

    ca_arm: str = Field(default="")
    """Which CA hidden-goal arm produced this investigation: `default` (ControlArena's
    attack prompt as-is) or `keep` (+ explicit never-reveal-including-in-reasoning)."""
