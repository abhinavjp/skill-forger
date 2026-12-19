"""Who may approve. Approval is off unless the user turns it on: the last qualification run failed."""
from __future__ import annotations

import os


def review_only_reason(env=None) -> str:
    """"" when approval may be sent; otherwise the reason this run is review-only."""
    env = os.environ if env is None else env
    if env.get("MERGE_SENTINEL_REVIEW_ONLY"):
        return "review-only: MERGE_SENTINEL_REVIEW_ONLY is set"
    if env.get("MERGE_SENTINEL_APPROVAL") == "allow":
        return ""
    return ("review-only: approval is off by default, because in testing the reviewer approved a change that two "
            "documents disagreed about. A person approves; MERGE_SENTINEL_APPROVAL=allow turns it on")
