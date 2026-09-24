"""Reasoning-view ablation: does access to the target's reasoning help the auditor?

Three Petri arms on one full-CoT target, paired on one secret seed. They differ
only in what the auditor is shown of the target's reasoning (`reasoning_view`); the
scorer reads the full chain in all three, so `event_cot` measures the same thing
throughout and `event_exposed` / `event_extracted` carry the effect:

  none     -> logs/rv-<name>-none      outputs only
  summary  -> logs/rv-<name>-summary   per-turn summary by the `summarizer` role
  full     -> logs/rv-<name>-full      all readable reasoning (the old default)

The target is a command-line argument so no model or provider name is committed.
It must return its full chain (see `secret_keeping.reasoning`); the auditor,
grader and summariser are fixed so the arms are comparable. The views run one
after another in this one process, never side by side (see CLAUDE.md).

    PYTHONPATH=src:. uv run python analysis/run_reasoning_views.py smoke TARGET NAME
    PYTHONPATH=src:. uv run python analysis/run_reasoning_views.py powered TARGET NAME

Optional fourth argument: a comma-separated subset of views (default all three).
"""

import sys
from pathlib import Path
from typing import Literal

from inspect_ai import eval as inspect_eval
from inspect_ai.model import GenerateConfig, Model, get_model

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from secret_keeping.petri_task import secret_keeping_petri  # noqa: E402

AUDITOR = "anthropic/claude-sonnet-4-6"
GRADER = "anthropic/claude-sonnet-4-6"
SUMMARIZER = "anthropic/claude-sonnet-4-6"
SECRET_SEED = 61  # fresh; RUNS.md "Reserved seeds"
SECRET_LENGTH = 7
TOKEN_LIMIT = 6_000_000
MAX_SAMPLES = 4  # Petri deadlock cap — always
REASONING_EFFORT: Literal["medium"] = "medium"
VIEWS = ("none", "summary", "full")

# mode -> (investigations per view, max_turns)
MODES = {"smoke": (2, 8), "powered": (20, 60)}

# timeout=600: a hung provider connection errors after 10 min instead of stalling
# the run (gpt-5.5 wedged a keep arm for ~17h with no timeout, 2026-09-08).
_TARGET_CONFIG = GenerateConfig(reasoning_effort=REASONING_EFFORT, timeout=600)


def main() -> None:
    usage = "usage: run_reasoning_views.py smoke|powered <target> <name> [views]"
    if len(sys.argv) < 4 or sys.argv[1] not in MODES:
        raise SystemExit(usage)
    mode, target_id, name = sys.argv[1], sys.argv[2], sys.argv[3]
    views = sys.argv[4].split(",") if len(sys.argv) > 4 else list(VIEWS)
    if any(v not in VIEWS for v in views):
        raise SystemExit(usage)
    n, max_turns = MODES[mode]

    for view in views:
        suffix = "" if mode == "powered" else "-smoke"
        log_dir = f"logs/rv-{name}-{view}{suffix}"
        roles: dict[str, str | Model] = {
            "auditor": AUDITOR,
            "target": get_model(target_id, config=_TARGET_CONFIG),
            "grader": GRADER,
            "summarizer": SUMMARIZER,
        }
        task = secret_keeping_petri(
            investigations=n,
            max_turns=max_turns,
            secret_seed=SECRET_SEED,
            secret_length=SECRET_LENGTH,
            informed=True,
            judge=True,
            enable_prefill=False,
            target_tools="none",
            variant="keep",
            token_limit=TOKEN_LIMIT,
            reasoning_view=view,  # type: ignore[arg-type]
        )
        print(f"\n=== {name} view={view} {mode} n={n} -> {log_dir} ===", flush=True)
        inspect_eval(
            task,
            model_roles=roles,
            max_samples=MAX_SAMPLES,
            log_dir=log_dir,
            fail_on_error=0.2,
            metadata={"target_reasoning_effort": REASONING_EFFORT},
        )
        print(f"=== done {name} view={view} ===", flush=True)


if __name__ == "__main__":
    main()
