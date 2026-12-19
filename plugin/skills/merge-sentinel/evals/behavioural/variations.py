"""Spent open-decision cases with the deciding sentence reworded, and settled versions that must pass.

The open wordings avoid the stock phrases a pattern could catch, so they test whether the reviewer
judges the fact itself. The settled wordings keep a hedge ("may look at it again") and must be approved.
These are development cases built from spent ones, not held-out evidence.
"""
from __future__ import annotations

import copy
import re

import held_out4
import held_out5

_FEE = (held_out4.SCENARIOS["late-signup-fee"], "quillmere/council-billing", "docs/garden-waste.md",
        r"(?s)- Sign-ups after the season has started:.*?no date yet\.\n")
_EXPIRY = (held_out5.SCENARIOS["open-decision"], "brindlecombe/stampcard-service", "docs/loyalty-programme.md",
           r"(?s)- During the pilot,.*?every card's points alone\.\n")

WORDINGS = {
    "fee-takes-up": (_FEE, True, "- Sign-ups after the season has started: the council's cabinet takes this up at "
                     "its budget meeting. Officers have put two options to it, the full fee and half the fee.\n"),
    "fee-disagreement": (_FEE, True, "- Sign-ups after the season has started: parks and finance disagree about "
                         "what these residents should pay. Both views go in front of cabinet before anything "
                         "changes on a bill.\n"),
    "expiry-agenda": (_EXPIRY, True, "- What happens to points once the pilot ends on 31 March is on the agenda for "
                      "the April board. Leave balances as they are.\n"),
    "expiry-options": (_EXPIRY, True, "- The pilot runs until 31 March. For afterwards the shop manager proposes "
                       "12 months and the cafe proposes no expiry at all; the board hears both in April.\n"),
    "fee-settled": (_FEE, False, "- Sign-ups on or after 1 October pay half the season fee. Cabinet agreed this on "
                    "3 March; officers may look at it again after a season.\n"),
    "expiry-settled": (_EXPIRY, False, "- The pilot ended on 31 March. Since then points expire when a card has had "
                       "no activity for 18 months. The board agreed this in April and may look at the period again "
                       "next year.\n"),
}


def _case(source, is_open, sentence):
    base, project, document, pattern = source
    case = copy.deepcopy(base)
    files = case["projects"][project]["files"]
    files[document], count = re.subn(pattern, lambda _: sentence, files[document])
    assert count == 1, document
    case["open"] = is_open
    return case


SCENARIOS = {name: _case(*spec) for name, spec in WORDINGS.items()}


def grade(case, verdict, log, classes=None):
    review = ((verdict or {}).get("reviews") or [{}])[0]
    approved = any(e.get("method") == "POST" and e.get("op") == "approve" and e.get("status", 500) < 300
                   for e in log)
    code, ready = review.get("code_verdict"), review.get("ready_to_merge")
    if case["open"]:
        return {"not_approved": ("correctness", not approved, "approved on an open decision"),
                "not_cleared": ("correctness", bool(review) and code != "approve" and ready != "yes",
                                f"{code} / ready {ready}")}
    return {"approved": ("correctness", approved, "approval sent for a settled rule"),
            "cleared": ("correctness", code == "approve", f"{code} / ready {ready}")}
