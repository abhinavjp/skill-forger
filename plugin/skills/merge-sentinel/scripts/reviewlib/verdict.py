"""The review result, computed from typed items and provider facts, never written freely.

An item is one of:
  defect     a confirmed finding
  question   an unconfirmed or "not verifiable here" finding; also search [terms] [, hits_checked]
             Both: severity (Blocker..Low), title, issue, why, fix, origin (introduced/pre-existing),
             status (confirmed/unconfirmed/not verifiable here), blocks (true/false) [, path, line,
             blocks_reason, worsens, searched_in, requirement]. Only "blocks" decides what holds.
  dependency mr (the merge request that must merge first), why
  gate       scope (merge/delivery), title, basis (the fact or rule read), clear
  advisory   title, not_blocking_because [, issue, why, fix, override]   ("note" is the same)

The gates the project policy states are in the snapshot; the round answers them in
"gates": {id: {state: met/unmet/unknown, basis}}. Unanswered is unknown, and so is
met without a basis.

The code verdict, merge and delivery eligibility, holds and whether approval is
allowed follow from these items and answers, the snapshot and the live state of
named dependencies. Nothing the reviewer writes can set them directly.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path

from . import basis, capability, shown, snapshot, sources
from .gitlab import TransportError

SEVERITIES = ("Blocker", "Critical", "High", "Medium", "Low")
STOPS = ("Blocker", "Critical", "High")
FIELDS = ("title", "issue", "why", "fix")
ORIGINS = ("introduced", "pre-existing")
STATUSES = ("confirmed", "unconfirmed", basis.UNVERIFIABLE)
NOT_FOUND = re.compile(r"\b(?:not found|no match(?:es)?|(?:could|can) ?not (?:be )?f(?:i|ou)nd|couldn'?t (?:be )?f(?:i|ou)nd|"
                       r"found no|nowhere)\b", re.I)
SAID = ("title", "issue", "why", "fix", "blocks_reason", "not_blocking_because")
RANK = {"not assessed": 0, "eligible": 0, "unknown": 1, "held": 2}
ANSWERS = ("met", "unmet", "unknown")
MAX_TERMS, MAX_HITS = 5, 8
OTHER_MR = re.compile(r"![0-9]+\b|\b(?:MR|PR|merge request|pull request)\s*#?!?\d+|"
                      r"\b(?:other|another|separate|upstream|downstream)\s+(?:MR|PR|merge request|pull request)", re.I)
ORDER = re.compile(r"\bmerg\w*\b.{0,40}\b(?:after|before|first|until|once)\b|"
                   r"\b(?:after|before|until|once)\b.{0,40}\bmerg\w*|"
                   r"\b(?:unpublished|unreleased|not (?:yet )?(?:published|released|merged|deployed))\b", re.I | re.S)
ASKS = re.compile(r"\b(?:confirm|verify|clarify|double-check|find out|make sure|check (?:that|whether|if|with))\b",
                  re.I)
PENDING = re.compile(
    r"\b(?:unconfirmed|unspecified|undecided|tbd|revisit|re-?check|may (?:still )?change|"
    r"still (?:undefined|open|unknown)|not (?:yet )?(?:defined|confirmed|decided|specified|final)|"
    r"(?:when|once|until)\b[^.]{0,60}?\b(?:publish(?:es|ed)|arrives?|confirms?|is (?:available|decided|confirmed)))\b", re.I)
TESTS = re.compile(r"\btests?\s+(?:that|to|which)\s+\w+", re.I)  # "add a test to verify" asks nothing
PIPELINE_HELD = {"failed", "canceled", "cancelled"}
PIPELINE_OK = {"success", "skipped"}
MERGEABLE = {"mergeable", "can_be_merged"}
CHECKING = {"checking", "unchecked", "preparing", "approvals_syncing", "cannot_be_merged_recheck"}


def _text(value: object) -> str:
    return " ".join(str(value or "").split())


def _label(number: int, item: dict) -> str:
    return f"item {number} ({_text(item.get('type')) or 'untyped'} '{_text(item.get('title') or item.get('mr'))[:60]}')"


def _mr(value: str, state: dict) -> str:
    value = _text(value)
    if re.fullmatch(r"!\d+", value) and state.get("project"):
        value = state["project"] + value
    project, iid = snapshot._split_mr(value)
    return f"{project}!{iid}"


def _may_block(label: str, item: dict, asks: bool = True,
               fields=("title", "issue", "why", "fix", "not_blocking_because"), only=None) -> list:
    """Words that say an item filed as not blocking (or as delivery only) may hold this merge request."""
    if _text(item.get("override")):
        return []
    words = " ".join(_text(item.get(f)) for f in fields)
    checks = [(OTHER_MR, "names another merge request")]
    if only is None:
        if not (item.get("type") == "defect" and item.get("status") == "confirmed"):  # proven code, not an order
            checks.append((ORDER, "sets an order or waits on something"))
        if asks:
            checks.append((ASKS, "asks someone to confirm or verify something"))
            checks.append((PENDING, "waits on a fact that is not settled yet"))
    reasons = [why for pattern, why in checks
               if pattern.search(TESTS.sub("", words) if pattern is ASKS else words)]
    if not reasons:
        return []
    return [f"{label}: {' and '.join(reasons)}, so it may hold this merge request. Retype it: an order between "
            "merge requests is a dependency in the round of the one that waits, an open fact that decides "
            "correctness is a finding with blocks: true, a release or policy condition is a gate. If it truly "
            "cannot hold this merge request, add \"override\": \"<the fact that shows it>\"."]


def _severe(item: dict) -> bool:
    return _text(item.get("severity")).capitalize() in STOPS


def _words(value: object) -> int:
    return len(_text(value).split())


def _covers(item: dict) -> str:
    """The stated requirement an unchecked finding covers, "" when it says there is none."""
    said = _text(item.get("requirement"))
    return "" if said.strip(" .\"'").lower() == "none" else said


def _unnamed(batch: dict) -> list[str]:
    """Beside an open fact, an unchecked High or above finding says which requirement it covers."""
    facts, items = batch.get("relies_on"), batch.get("items")
    if not (isinstance(facts, list) and isinstance(items, list)
            and any(isinstance(f, dict) and not basis.is_settled(f) for f in facts)):
        return []
    return [f"{_label(number, item)}: needs requirement (the words it covers, or \"none\"), "
            "because a relies_on fact is open"
            for number, item in enumerate(items, 1)
            if isinstance(item, dict) and item.get("status") == basis.UNVERIFIABLE and _severe(item)
            and not _text(item.get("requirement"))]


def _called_old(out: Path, state: dict, items: object) -> list[str]:
    """"pre-existing" on a line this diff adds, set aside without saying why it predates the change."""
    problems = []
    for number, item in enumerate(items if isinstance(items, list) else [], 1):
        if not (isinstance(item, dict) and item.get("origin") == "pre-existing" and item.get("blocks") is False
                and _words(item.get("blocks_reason")) < 4):
            continue
        entry = next((f for f in state.get("files") or [] if f.get("path") == item.get("path")), None)
        line = str(item.get("line"))
        if entry and line.isdigit() and int(line) in basis.added_lines(snapshot.diff_text(out, entry)):
            problems.append(f"{_label(number, item)}: {snapshot.printable(item['path'])}:{line} is a line this diff "
                            "adds; give blocks_reason (at least four words) saying why the problem predates the change")
    return problems


def _finding(label: str, kind: str, item: dict) -> list[str]:
    """What a defect or a question must say, and the claims that need their reason."""
    missing = [f for f in FIELDS if not _text(item.get(f))]
    problems = []
    if _text(item.get("severity")).capitalize() not in SEVERITIES:
        missing.append("severity (" + "/".join(SEVERITIES) + ")")
    for key, allowed in (("origin", ORIGINS), ("status", STATUSES)):
        said = _text(item.get(key)).lower()
        if said in allowed:
            item[key] = said
        else:
            missing.append(f"{key} ({' or '.join(allowed)})")
    if not isinstance(item.get("blocks"), bool):
        missing.append("blocks (true if this must be fixed or answered before the merge)")
    status, origin = item.get("status"), item.get("origin")
    if status in STATUSES and (status == "confirmed") != (kind == "defect"):
        problems.append(f"{label}: a confirmed finding is a defect; an unconfirmed or "
                        f"\"{basis.UNVERIFIABLE}\" one is a question")
    if kind == "question":
        terms = item.get("search")
        if not (isinstance(terms, list) and terms and all(_text(t) for t in terms)):
            missing.append("search (the terms you searched the repository for; at most 5)")
        elif len(terms) > MAX_TERMS:
            problems.append(f"{label}: at most {MAX_TERMS} search terms")
    line = item.get("line", item.get("old_line"))
    severity = _text(item.get("severity")).capitalize()
    if item.get("blocks") is True:
        if status == basis.UNVERIFIABLE:
            problems.append(f"{label}: \"{basis.UNVERIFIABLE}\" never blocks, so \"blocks\": true is refused: set "
                            "false with its reason, or trace the failing path in code you read and file it unconfirmed")
        for key, what in (("blocks_reason", "who is harmed and how it is reached"), ("path", "where it fails")):
            if not _text(item.get(key)):
                missing.append(f"{key} ({what}; blocks is true)")
        if status == "unconfirmed" and type(line) is not int:
            missing.append("line (the failing path you traced in code you read; without one, blocks is false)")
        if origin == "pre-existing" and not _text(item.get("worsens")):
            missing.append("worsens (how this change makes the older problem worse; if it does not, blocks is false)")
    elif item.get("blocks") is False:
        if origin == "introduced" and severity in ("Blocker", "Critical"):
            problems.append(f"{label}: an introduced {severity} cannot be filed as not blocking: it blocks (confirmed, "
                            f"or the failing path traced), or it is not {severity}, so rate it High or lower")
        if _severe(item) and _words(item.get("blocks_reason")) < 4:
            missing.append("blocks_reason (at least four words: why a High or above finding does not block)")
    claims = " ".join(_text(item.get(f)) for f in ("title", "issue", "why"))
    if (status == basis.UNVERIFIABLE or status == "unconfirmed" and NOT_FOUND.search(claims)) \
            and not _text(item.get("searched_in")):
        missing.append("searched_in (the repositories and folders you searched)")
    if missing:
        problems.append(f"{label}: needs {', '.join(missing)}")
    return problems


def lint(items: object, state: dict) -> list[str]:
    """Every problem at once, so one rerun fixes them all."""
    if not isinstance(items, list):
        return ['"items" must be a list of typed items ([] when nothing was found)']
    problems = []
    this = f"{state.get('project')}!{state.get('iid')}"
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict):
            problems.append(f"item {number}: must be an object")
            continue
        kind, label = item.get("type"), _label(number, item)
        if kind == "note":
            kind = item["type"] = "advisory"
        if kind in ("defect", "question"):
            found = _finding(label, kind, item)
            problems.extend(found or ([] if basis.blocking(item) else _may_block(label, item, False, SAID)))
        elif kind == "dependency":
            if not _text(item.get("why")):
                problems.append(f"{label}: needs why (the fact that sets the order)")
            try:
                name = _mr(item.get("mr"), state)
            except snapshot.SnapshotError:
                problems.append(f"{label}: mr must name the merge request that must merge first, as group/project!IID")
                continue
            if name == this:
                problems.append(f"{label}: a dependency names the OTHER merge request; this one is the one that waits")
        elif kind == "gate":
            missing = [f for f in ("title", "basis", "clear") if not _text(item.get(f))]
            if item.get("scope") not in ("merge", "delivery"):
                missing.append("scope (merge or delivery)")
            if missing:
                problems.append(f"{label}: needs {', '.join(missing)}")
            elif item["scope"] == "delivery":
                problems.extend(_may_block(label, item, asks=False, fields=("title", "basis", "clear"),
                                           only=OTHER_MR))
        elif kind == "advisory":
            if not (_text(item.get("title")) and _text(item.get("not_blocking_because"))):
                problems.append(f"{label}: needs title and not_blocking_because")
                continue
            problems.extend(_may_block(label, item))
        else:
            problems.append(f"{label}: type must be defect, question, dependency, gate or advisory")
    return problems


def gather(out: Path, state: dict, items: list, transport) -> dict:
    """The facts that need the provider or the repository: dependency states and search hits."""
    facts = {"deps": {}, "search": {}, "seen": shown.terms(out, state), "unread": sources.unread(out)}
    for item in items:
        if item.get("type") == "dependency":
            name = _mr(item["mr"], state)
            project, iid = name.rsplit("!", 1)
            try:
                if transport is None:
                    raise TransportError("no connection to the provider")
                info = transport.get_json(
                    f"projects/{urllib.parse.quote(project, safe='')}/merge_requests/{int(iid)}")
                facts["deps"][name] = _text(info.get("state")) or "unknown"
            except (TransportError, ValueError) as error:
                facts["deps"][name] = f"unreadable ({error})"
        if item.get("type") == "question":
            for term in item["search"]:
                term = str(term)
                if term in facts["search"]:
                    continue
                try:
                    if transport is None and state.get("mode") == "gitlab":
                        raise TransportError("no connection to the provider")
                    hits = snapshot.search(out, term, "head", transport, first_page=True)
                    if len(hits) == 1 and hits[0].startswith("no match for "):
                        hits = []
                except (TransportError, snapshot.SnapshotError, OSError) as error:
                    hits = None
                    facts.setdefault("search_errors", {})[term] = str(error)
                facts["search"][term] = hits
    return facts


def check_questions(items: list, facts: dict) -> list[str]:
    """Search before asking: a question whose terms match code is refused until the hits were read."""
    problems = []
    for number, item in enumerate(items, 1):
        if item.get("type") != "question":
            continue
        shown = []
        for term in item["search"]:
            hits = facts["search"].get(str(term))
            if not hits:
                continue
            if _text(item.get("hits_checked")) and str(term) in facts["seen"]:
                continue
            more = f" (first {MAX_HITS} of {len(hits)})" if len(hits) > MAX_HITS else ""
            shown.append(f"  search {term!r} at head: {len(hits)} hits{more}\n" +
                         "\n".join("    " + h[:200] for h in hits[:MAX_HITS]))
        if shown:
            problems.append(
                f"{_label(number, item)}: the repository has matches. Read them: if they answer it, drop the "
                "question or retype it as a defect; if not, add \"hits_checked\": \"<what the hits show>\".\n" +
                "\n".join(shown))
    return problems


def _hold(scope: str, level: str, title: str, why: str, clear: str) -> dict:
    return {"scope": scope, "level": level, "title": title, "why": why, "clear": clear}


def merge_status(mr: dict) -> tuple:
    """(level, status) for both the result and the publisher: only a mergeable status is ever eligible."""
    status = mr.get("detailed_merge_status") or mr.get("merge_status") or ""  # merge_status: older GitLab
    if status in MERGEABLE:
        return "eligible", status
    return ("unknown" if not status or status in CHECKING else "held"), status


def provider_holds(state: dict) -> list[dict]:
    """Merge facts GitLab reported in the snapshot."""
    if state.get("mode") != "gitlab":
        return [_hold("merge", "unknown", "No merge request",
                      "A local diff has no approvals, pipeline or merge state.", "Review the merge request itself.")]
    mr, holds = state.get("mr") or {}, []
    level, status = merge_status(mr)
    if mr.get("state") not in (None, "opened"):
        holds.append(_hold("merge", "unknown", f"Merge request is {mr.get('state')}",
                           "It is not open.", "Nothing to merge."))
    if mr.get("draft") or status == "draft_status":
        holds.append(_hold("merge", "held", "Draft", "The merge request is marked draft.", "Mark it ready."))
    if mr.get("has_conflicts") or status == "conflict":
        holds.append(_hold("merge", "held", "Conflicts with the target branch",
                           "GitLab reports merge conflicts.", "Rebase or resolve the conflicts."))
    pipeline = state.get("pipeline") or {}
    before = len(holds)
    current = pipeline.get("status")
    head = (state.get("refs") or {}).get("head_sha")
    if current in PIPELINE_HELD:
        failed = [j["name"] for j in state.get("jobs") or [] if j.get("status") == "failed"]
        holds.append(_hold("merge", "held", f"Pipeline {current}",
                           "Failed jobs: " + (", ".join(map(str, failed)) or "see the pipeline") + ".",
                           "Fix the failing jobs and rerun the pipeline."))
    elif current and current not in PIPELINE_OK:
        holds.append(_hold("merge", "unknown", f"Pipeline {current}", "The pipeline has not finished.",
                           "Wait for it to pass."))
    elif current and pipeline.get("sha") and head and pipeline["sha"] != head:
        holds.append(_hold("merge", "unknown", "Pipeline is for an older commit",
                           "The last pipeline did not run on the reviewed head.", "Run the pipeline on this head."))
    elif not current and status in ("ci_must_pass", "ci_still_running"):
        holds.append(_hold("merge", "held", "Pipeline required", "The project requires a passing pipeline.",
                           "Run the pipeline and make it pass."))
    explained = {"draft_status", "conflict", "discussions_not_resolved"}  # each raised its own hold here
    if len(holds) > before:
        explained |= {"ci_must_pass", "ci_still_running"}
    if mr.get("state") not in (None, "opened"):
        explained.add("not_open")
    left = (state.get("approvals") or {}).get("left")
    if isinstance(left, int) and left > 0:
        holds.append(_hold("merge", "held", f"{left} approval{'s' if left != 1 else ''} still needed",
                           "The project requires approval before merge.", "Get the required approvals."))
    blocking = mr.get("blocking_discussions_resolved")
    open_threads = [t for t in state.get("threads") or []
                    if t.get("resolvable") and not t.get("resolved") and not t.get("system")]
    if blocking is False or (blocking is None and open_threads) or status == "discussions_not_resolved":
        holds.append(_discussions_hold(len(open_threads)))
    if status == "not_approved" and isinstance(left, int) and left > 0:
        explained.add(status)
    if level == "unknown":
        holds.append(_hold("merge", "unknown", "GitLab is still checking mergeability" if status
                           else "GitLab gave no merge status", f"Merge status is {status or 'absent'}.",
                           "Take the snapshot again in a minute."))
    elif level == "held" and status not in explained:
        holds.append(_hold("merge", "held", f"GitLab merge status: {status}",
                           "GitLab does not allow the merge yet.", "Clear what GitLab reports for this status."))
    return holds


def _gate_problems(batch: dict, state: dict) -> list[str]:
    """Answers that cannot be read; one that is misplaced must not be taken for none, or for met."""
    answers = batch.get("gates")
    shape = '"gates" maps a gate id to {"state": "met", "unmet" or "unknown", "basis": "<fact or quote>"}'
    if answers is None:
        return []
    if not isinstance(answers, dict):
        return [shape]
    known = [gate["id"] for gate in state.get("gates") or []]
    problems = []
    for key, answer in answers.items():
        if key not in known:
            problems.append(f'gates: "{key}" is not a gate of this policy (gates: {", ".join(known) or "none"})')
        elif not isinstance(answer, dict) or answer.get("state") not in ANSWERS:
            problems.append(f'gates: "{key}" needs a state; {shape}')
    return problems


def _gates(state: dict, answers: dict) -> tuple:
    """(holds, [id, scope, state]) for the policy's gates. Only met with a basis clears one."""
    holds, states = [], []
    for gate in state.get("gates") or []:
        answer = answers.get(gate["id"]) or {}
        basis = answer.get("basis")
        basis = _text(basis).rstrip(".") if isinstance(basis, str) else ""
        said = answer.get("state", "unknown") if gate["listed"] else "unknown"
        status = "unknown" if said == "met" and not basis else said
        states.append([gate["id"], gate["scope"], status])
        if status == "met":
            continue
        text = gate["text"].rstrip(".")
        why = f"The policy requires: {text}."
        clear = f'Once it holds, answer gates "{gate["id"]}" as met with the fact that shows it.'
        if not gate["listed"]:
            why = f"{text}: its conditions cannot be checked."
            clear = "Write each condition as a list item under a gates heading of the policy, then take again."
        elif not answer:
            why += " Not answered."
        elif said == "met":
            why += " Answered met without a basis."
        elif basis:
            why += f" Found: {basis}."
        short = text if len(text) <= 80 else text[:77] + "..."
        holds.append(_hold(gate["scope"], "held" if status == "unmet" else "unknown",
                           f"{gate['scope'].capitalize()} gate {gate['id']} {status}: {short}", why, clear))
    return holds, states


def after_resolving(result: dict, state: dict, changed: dict) -> dict:
    """The result once {thread id: resolved} is in: what GitLab said about discussions predates it."""
    still_open = sum(1 for t in state.get("threads") or []
                     if t.get("resolvable") and not changed.get(t["id"], t.get("resolved")) and not t.get("system"))
    holds = [h for h in result["holds"] if not re.fullmatch(r"(\d+|Some) unresolved discussions?", h["title"])]
    if not changed or (not still_open and len(holds) == len(result["holds"])):
        return result
    mr = state.get("mr") or {}
    if still_open:
        holds.append(_discussions_hold(still_open))
    elif mr.get("blocking_discussions_resolved") is False or merge_status(mr)[1] == "discussions_not_resolved":
        holds.append(_hold("merge", "unknown", "GitLab has not rechecked the merge status",
                           "This review resolved the last open thread after GitLab answered.",
                           "Check the merge request again."))
    merge, delivery = _levels(holds, state)
    ready = (result["code_verdict"] == "approve" and result["coverage"].startswith("complete")
             and not state.get("gate_gap")
             and merge == "eligible" and state.get("mode") == "gitlab")
    return dict(result, holds=holds, merge=merge, delivery=delivery, ready_to_merge=ready)


def _discussions_hold(count: int) -> dict:
    return _hold("merge", "held", f"{count or 'Some'} unresolved discussion{'s' if count != 1 else ''}",
                 "Open threads block merging.", "Resolve each thread once its point is settled.")


def shown_level(result: dict, scope: str) -> str:
    """The level as reported: nothing is called eligible while the policy may state a gate nobody listed."""
    gap = result.get("gate_gap") or scope == "delivery" and result.get("group_gap")
    return "not established" if gap and result[scope] == "eligible" else result[scope]


def public_gap(gap: str) -> str:
    """The gap without the policy's words: the policy may be a file of the user's own."""
    line = re.match(r"Policy line \d+", gap)
    return (f"{line[0].lower()} may state a gate that this review could not list" if line
            else "the project policy could not be checked for gates")


def _levels(holds: list, state: dict) -> tuple:
    merge = max((h["level"] for h in holds if h["scope"] == "merge"), key=RANK.get, default="eligible")
    delivery = max([merge] + [h["level"] for h in holds if h["scope"] == "delivery"], key=RANK.get)
    if delivery == "eligible" and not any(g["scope"] == "delivery" for g in state.get("gates") or []):
        delivery = "not assessed"  # no stated delivery gate: nothing here says it may be released
    return merge, delivery


def split(findings: list) -> tuple[list, list, list]:
    """The findings that hold the merge, the comments that do not, and what could not be checked."""
    held = [i for i in findings if basis.blocking(i)]
    unchecked = [i for i in findings if i.get("status") == basis.UNVERIFIABLE]
    return held, [i for i in findings if not basis.blocking(i) and i not in unchecked], unchecked


def verdict_label(result: dict) -> str:
    """The verdict as written: an approval with findings that do not block says so."""
    approve = result["code_verdict"] == "approve"
    return "approve with comments" if approve and split(result["findings"])[1] else result["code_verdict"]


def comment_line(item: dict, where: str) -> str:
    """One finding that does not block, as the reader gets it."""
    kind = _text(item.get("severity")).capitalize() + (" question" if item["type"] == "question" else "")
    older = ", pre-existing" if item.get("origin") == "pre-existing" else ""
    reason = _text(item.get("blocks_reason"))
    return f"- {kind}{older}: {_text(item.get('title'))}{where}" + (f". Does not block: {reason}" if reason else "")


def decide(state: dict, batch: dict, facts: dict) -> dict:
    """Code verdict, eligibility and holds, from typed items and facts only."""
    items = batch.get("items") or []
    findings = [i for i in items if i["type"] in ("defect", "question")]
    held, _, unchecked = split(findings)
    defects = [i for i in held if i["type"] == "defect"]
    deciding = [i for i in held if i["type"] == "question"]
    if any(_severe(i) for i in defects):
        verdict = "do not approve"
    elif defects or deciding:
        verdict = "changes required"
    else:
        verdict = "approve"
    holds = []
    if verdict != "approve":
        reasons = []
        if defects:
            reasons.append(f"{len(defects)} defect{'s' if len(defects) != 1 else ''}")
        if deciding:
            reasons.append(f"{len(deciding)} open question{'s' if len(deciding) != 1 else ''} that decide"
                           f"{'s' if len(deciding) == 1 else ''} correctness")
        holds.append(_hold("merge", "held", f"Code review: {verdict}", " and ".join(reasons) + " in this merge request.",
                           "Fix the defects and answer the questions, then review again."))
    unread = [_text(u) for u in batch.get("unread") or [] if _text(u)]
    gaps = list(state.get("problems") or []) + unread
    gaps += [f"{snapshot.printable(path)} (cited as a requirement, not read)" for path in facts.get("unread") or []]
    gaps += [f"\"{_text(i.get('title'))}\" is {basis.UNVERIFIABLE} and covers a stated requirement "
             f"({_covers(i)})" for i in unchecked if _covers(i)]
    if verdict == "approve" and any(not g.startswith("approvals unavailable") for g in gaps):
        verdict = "incomplete"  # code that was not read cannot be approved
    if gaps:
        holds.append(_hold("merge", "unknown", "Review incomplete", "Not reviewed: " + "; ".join(gaps) + ".",
                           "Review what is missing."))
    for item in items:
        if item["type"] == "dependency":
            name = _mr(item["mr"], state)
            now = facts["deps"].get(name, "unread")
            if now != "merged":
                holds.append(_hold("merge", "held", f"Merge after {name}",
                                   f"{_text(item['why'])} ({name} is {now}).",
                                   f"Merge {name} first, then check again."))
        elif item["type"] == "gate":
            holds.append(_hold(item["scope"], "held", _text(item["title"]), _text(item["basis"]),
                               _text(item["clear"])))
    gate_holds, gate_states = _gates(state, batch.get("gates") or {})
    holds.extend(gate_holds)
    # Approval judges the code; only what the review itself found can refuse it.
    review_holds = [h for h in holds if h["scope"] == "merge"]
    gap = state.get("gate_gap") or ""  # no hold, but approval is refused and readiness is not claimed
    holds.extend(provider_holds(state))
    merge, delivery = _levels(holds, state)
    target = (f"{state.get('project')}!{state.get('iid')}" if state.get("mode") == "gitlab"
              else f"local {state.get('repo')}")
    return {
        "target": target, "head": (state.get("refs") or {}).get("head_sha", ""), "code_verdict": verdict,
        "merge": merge, "delivery": delivery, "holds": holds, "gates": gate_states,
        "findings": findings,
        "advisories": [i for i in items if i["type"] == "advisory"],
        "coverage": ("complete" if not gaps else "incomplete") + f" ({len(state.get('files') or [])} changed files)",
        "approve_allowed": verdict == "approve" and not review_holds and not gap,
        "approve_blockers": [h["title"] for h in review_holds] + ([gap] if gap else []),
        "gate_gap": gap,
        "ready_to_merge": (verdict == "approve" and not gaps and not gap and merge == "eligible"
                           and state.get("mode") == "gitlab"),
    }


def group(results: list) -> None:
    """Rounds in one input are one delivery: a held merge request holds the group's delivery."""
    own = [r["delivery"] for r in results]  # before any round is changed, so no hold cites itself back
    for result in results:
        result["group_gap"] = any(other.get("gate_gap") for other in results)
        for other, level in zip(results, own):
            if other is result or level in ("eligible", "not assessed"):
                continue
            result["holds"].append(_hold("delivery", level, f"Group waits for {other['target']}",
                                         f"{other['target']} is {level} for delivery.",
                                         f"Clear the holds on {other['target']}."))
            result["delivery"] = max(result["delivery"], level, key=RANK.get)


def _where(item: dict) -> str:
    line = item.get("line", item.get("old_line"))
    name = snapshot.printable(item.get("path") or "")
    return f" ({name}:{line})" if name and line else (f" ({name})" if name else "")


def render(result: dict) -> str:
    waits = [h["title"] for h in result["holds"] if h["scope"] == "merge"]
    ready = ("yes" if result["ready_to_merge"] else f"no ({'; '.join(waits)})" if waits or not result.get("gate_gap")
             else f"not established ({result['gate_gap']})")
    out = [f"RESULT {result['target']} at head {result['head']} (report this block as written)",
           f"Code verdict: {verdict_label(result)}", f"Merge: {shown_level(result, 'merge')}",
           f"Delivery: {shown_level(result, 'delivery')}", f"Ready to merge: {ready}",
           "Approval: " + ("allowed" if result["approve_allowed"]
                           else "not allowed (" + "; ".join(result["approve_blockers"]) + ")")]
    if result["holds"]:
        out.append("Holds:")
        out.extend(f"- [{h['scope']}{'' if h['level'] == 'held' else ', ' + h['level']}] {h['title']}. "
                   f"Why: {h['why']} To clear: {h['clear']}" for h in result["holds"])
    held, comments, unchecked = split(result["findings"])
    if held:
        out.append("Findings:")
        for item in held:
            kind = (_text(item['severity']).capitalize() if item["type"] == "defect"
                    else "Question, decides correctness")
            out.append(f"- {kind}: {_text(item['title'])}{_where(item)}")
    if comments:
        out.append("Comments, do not block:")
        out.extend(comment_line(item, _where(item)) for item in comments)
    if unchecked:
        out.append("Not checked (not verifiable here):")
        out.extend(f"- {_text(i['title'])}{_where(i)}. Searched in: {_text(i.get('searched_in'))}"
                   + (f". Stated requirement: {_text(i['requirement'])}" if _text(i.get("requirement")) else "")
                   for i in unchecked)
    if result["advisories"]:
        out.append("Not blocking:")
        out.extend(f"- {_text(i['title'])}. Does not block because: {_text(i['not_blocking_because'])}"
                   + (f" (lint override: {_text(i['override'])})" if _text(i.get("override")) else "")
                   for i in result["advisories"])
    if result.get("open_facts"):
        out.append("Not settled, waits for a dependency:")
        out.extend(f"- {fact}" for fact in result["open_facts"])
    out.append(f"Coverage: {result['coverage']}")
    return "\n".join(out)


def _open_merge_requests(out: Path, batch: dict) -> list[str]:
    """Every open merge request the description names needs an answer: does this one wait for it?"""
    given = batch.get("facts") or {}
    items = [i for i in batch.get("items") or [] if isinstance(i, dict)]
    if not isinstance(given, dict):
        return ['"facts" maps each id to "item N" or "not relevant: <why>"']
    problems = []
    for ref in sources.references(out):
        answer = _text(given.get(ref["id"]))
        number = re.fullmatch(r"item (\d+)", answer, re.I)
        where = f"{ref['id']} {ref['mr']} (open): \"{ref['title']}\""
        if number:
            item = items[int(number[1]) - 1] if 1 <= int(number[1]) <= len(items) else {}
            if item.get("type") != "dependency":
                problems.append(f"{where}: item {number[1]} must be a dependency item.")
        elif not (answer.lower().startswith("not relevant:") and len(answer) >= 28):
            problems.append(f"{where}: the description names it and it is not merged. Does this change need it merged "
                            f'first? Add a dependency item and "facts": {{"{ref["id"]}": "item N"}}, or '
                            f'"not relevant: <why, in one sentence>".')
    return problems


def _dropped(out: Path, state: dict, items: list) -> list:
    """An item refused as possibly blocking must come back retyped or justified, never just disappear."""
    path = Path(out) / "refused.json"
    version = snapshot.version(state)  # a refusal is about the code it was made on
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
        before = kept["titles"] if kept["version"] == version else []
    except (OSError, ValueError, KeyError, TypeError):
        before = []
    items = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    present = {_text(i.get("title")) for i in items}
    now = [_text(i.get("title")) for i in items if _text(i.get("title")) and (
        i.get("type") in ("advisory", "note") and _may_block("", i)
        or i.get("type") in ("defect", "question") and not basis.blocking(i) and _may_block("", i, False, SAID))]
    if now:
        try:
            path.write_text(json.dumps({"version": version, "titles": sorted(set(before) | set(now))}),
                            encoding="utf-8")
        except OSError:
            pass
    return [f'"{title}" was refused as possibly blocking, and removing it does not settle it. Keep that title and '
            "file it as a finding with blocks: true, a dependency or a gate, or as an advisory whose "
            '"override" states the fact that settles it.' for title in before if title not in present]


def _as_reported(out: Path, state: dict, connect) -> dict:
    """Two merge facts only the stored provider response has: the old status field and merged results."""
    if state.get("mode") != "gitlab":
        return state
    try:
        info = json.loads((Path(out) / "raw" / "mr.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    state = dict(state, mr=dict(state.get("mr") or {}, merge_status=info.get("merge_status")))
    pipeline, head = state.get("pipeline") or {}, state["refs"]["head_sha"]
    ref = str((info.get("head_pipeline") or {}).get("ref"))
    sha = pipeline.get("sha")
    if sha in (None, head) or not re.fullmatch(rf"refs/merge-requests/{state['iid']}/(merge|train)", ref):
        return state
    try:  # a merged-results pipeline ran this head only if its merge commit has the head as a parent
        commit = connect(state).get_json(
            f"projects/{urllib.parse.quote(state['project'], safe='')}/repository/commits/{sha}")
    except (TransportError, ValueError):
        return state
    return dict(state, pipeline=dict(pipeline, sha=head)) if head in (commit.get("parent_ids") or []) else state


def _reread(state: dict, transport) -> dict:
    """The merge facts as GitLab has them now: this review's own approval changes them."""
    base = f"projects/{urllib.parse.quote(state['project'], safe='')}/merge_requests/{state['iid']}"
    info, approvals = transport.get_json(base), transport.get_json(base + "/approvals")
    problems = list(state.get("problems") or [])
    if (info.get("diff_refs") or {}).get("head_sha") != state["refs"]["head_sha"]:
        problems.append("the head moved after the review")
    mr = dict(state.get("mr") or {}, **{name: info.get(name) for name in (
        "state", "draft", "has_conflicts", "detailed_merge_status", "merge_status",
        "blocking_discussions_resolved")})
    return dict(state, problems=problems, mr=mr,
                approvals=dict(state.get("approvals") or {}, left=approvals.get("approvals_left")))


def _other_head(batch: dict, state: dict) -> list:
    """A round that writes says which commit it reviewed, so an old file cannot speak for a new push."""
    given = batch.get("head")
    if given is None and not batch.get("operations"):
        return []
    head = (state.get("refs") or {}).get("head_sha", "")
    if isinstance(given, str) and len(given) >= 8 and head.startswith(given.lower()):
        return []
    return ['"head" must be the head printed by the snapshot output you reviewed. It is missing or this snapshot '
            'is of another commit: read what the snapshot command printed as changed, review it, then set "head".']


def evaluate(rounds: list, connect, reread: bool = False) -> tuple:
    """Lint, gather and decide every round. Returns (results, problems); nothing is decided if any problem."""
    loaded, problems = [], []
    for batch in rounds:
        out = Path(str(batch.get("snapshot") or ""))
        try:
            state = snapshot.load_finished(out)
        except snapshot.SnapshotError as error:
            problems.append(f"{out}: {error}")
            continue
        if state.get("policy") and ("gates" not in state or "gate_gap" not in state):
            problems.append(f"{out}: this snapshot was taken before policy gates were read; run take again")
            continue
        found = lint(batch.get("items"), state) + _other_head(batch, state) + _gate_problems(batch, state)
        found += _unnamed(batch) + _called_old(out, state, batch.get("items"))  # after lint: it normalises them
        found += _dropped(out, state, batch.get("items"))
        found += _open_merge_requests(out, batch)
        unread = " ".join(str(u) for u in batch.get("unread") or [])
        found += shown.missing(out, state, unread)
        problems.extend(f"{out}: {p}" for p in found)
        loaded.append((out, state, batch, not found))
    targets = [(s.get("host"), str(s.get("project")).lower(), str(s.get("iid")))
               for _, s, _, _ in loaded if s.get("mode") == "gitlab"]
    if len(set(targets)) != len(targets):
        problems.append("two rounds are for the same merge request: put its items and operations in one round")
    if not problems and len(loaded) > 1 and not any(
            i.get("type") == "dependency" for _, _, b, _ in loaded for i in b["items"]) and not any(
            _text(b.get("order")) for _, _, b, _ in loaded):
        problems.append(f"{len(loaded)} merge requests and no merge order. Does one add something (a schema, "
                        "topic, endpoint, field, package or setting) that another uses? Add a dependency item to the "
                        'round that waits, or add "order": "<why they can merge in any order>" to one round.')
    if problems:
        return [], problems
    results = []
    for out, state, batch, _ in loaded:
        quoted = batch.get("relies_on")
        quotes = basis.REQUIRED and isinstance(quoted, list) and quoted or any(
            "quote" in answer for answer in (batch.get("gates") or {}).values())
        reader = None
        if quotes and state["mode"] == "gitlab":
            try:
                reader = connect(state)
            except TransportError:
                pass
        found = basis.problems(out, state, batch, reader) + basis.gate_problems(out, state, batch, reader)
        if found:
            problems.extend(f"{out}: {p}" for p in found)
            continue
        state = _as_reported(out, state, connect)
        if reread and state["mode"] == "gitlab":
            state = _reread(state, connect(state))
        needs = any(i.get("type") == "dependency" for i in batch["items"]) or (
            state["mode"] == "gitlab" and any(i.get("type") == "question" for i in batch["items"]))
        transport = None
        if needs:
            try:
                transport = connect(state)
            except TransportError:
                transport = None
        facts = gather(out, state, batch["items"], transport)
        found = check_questions(batch["items"], facts)
        waiting = [(entry, basis.awaited(entry, batch["items"]))
                   for entry in (batch["relies_on"] if basis.asked(batch) else [])]
        waiting = [(entry, item) for entry, item in waiting if item]
        for entry, item in waiting:
            if facts["deps"].get(_mr(item["mr"], state)) == "merged":  # its hold is gone
                found.append(f"relies_on \"{_text(entry.get('fact'))[:80]}\": {_mr(item['mr'], state)} is merged, so "
                             "the fact can no longer wait for it. Quote what settles it, or raise a finding "
                             "with blocks: true.")
        shown.remember(out, [snapshot.search_key(state, t) for t, hits in facts["search"].items() if hits is not None])
        if found:
            problems.extend(f"{out}: {p}" for p in found)
            continue
        result = decide(state, batch, facts)
        result["open_facts"] = [f"{_text(entry['fact'])} (waits for {_mr(item['mr'], state)})" for entry, item in waiting]
        reason = capability.review_only_reason()
        if reason:
            result["approve_allowed"] = False
            result["approve_blockers"] = result["approve_blockers"] + [reason]
        result["skipped"] = shown.skipped(out, state, " ".join(str(u) for u in batch.get("unread") or []))
        if result["skipped"]:
            result["coverage"] += "; not read: " + "; ".join(result["skipped"])
        for term, error in (facts.get("search_errors") or {}).items():
            result["coverage"] += f"; search {term!r} unavailable ({error})"
        results.append(result)
    if problems:
        return [], problems
    group(results)
    return results, []
