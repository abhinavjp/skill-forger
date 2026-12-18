"""Who may approve. Configurations that have not passed the approval tests review only."""
from __future__ import annotations

import os


def review_only_reason(env=None) -> str:
    """"" when approval may be sent; otherwise the reason this run is review-only."""
    env = os.environ if env is None else env
    if env.get("MERGE_SENTINEL_REVIEW_ONLY"):
        return "review-only: MERGE_SENTINEL_REVIEW_ONLY is set"
    if env.get("MERGE_SENTINEL_APPROVAL") == "allow" or env.get("CLAUDECODE"):
        return ""
    return ("review-only: approval is limited to Claude Code, the only host that passed the approval tests "
            "(set MERGE_SENTINEL_APPROVAL=allow to accept the risk elsewhere)")
