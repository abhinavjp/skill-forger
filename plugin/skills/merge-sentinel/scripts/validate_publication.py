"""Deterministic guard for external writes: authority, revision, ledger, duplicates.

    grant    --input GRANT  --ledger FILE   record authority the user gave
    revoke   --input GRANT  --ledger FILE
    validate --input FILE   --ledger FILE   one operation, or a batch in "operations"
    record   --input FILE   --ledger FILE   outcome of attempted writes
    status   --ledger FILE                  writes not yet confirmed

The ledger is one file per review subject. Reusing it on a follow-up is what
keeps authority and prevents repeated writes.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from reviewlib import capability
from reviewlib.models import (
    IncompatibleSchemaError,
    LockedError,
    ValidationError,
    atomic_write_json,
    canonical_json_bytes,
    file_lock,
    load_json,
    normalize_repo_path,
    require_schema,
)


OPERATIONS = {"top-level-note", "reply", "inline-discussion", "resolve", "reopen", "approve"}
NOTES = {"top-level-note", "reply", "inline-discussion"}  # the operations that write text
MAX_ATTEMPTS = 3  # the same write may fail this many times before a person looks
STATES = {"intended", "attempted", "confirmed", "failed", "uncertain"}
TRANSITIONS = {
    "intended": {"attempted", "confirmed", "failed", "uncertain"},
    "attempted": {"confirmed", "failed", "uncertain"},
    "uncertain": {"confirmed", "failed"},
    "failed": {"attempted", "confirmed", "uncertain"},
    "confirmed": set(),
}
MERGEABILITY = {"mergeable", "blocked", "indeterminate"}
SHARED_FIELDS = ("schema_version", "target", "snapshot", "remote", "conditions_met")
# GitLab runs such a line of a note as the writer's command. A command name ends at a space or the line's end,
# so a first word that goes on after "/" or "." is a path: /etc/app.conf.
QUICK_ACTION = re.compile(r"\s*/[A-Za-z](?![\w-]*[/.]\w)")


class QuickAction(ValidationError):
    """A body that would act on the merge request; the whole batch is refused."""


def no_quick_action(label: str, body: str) -> None:
    for line in body.splitlines():
        if QUICK_ACTION.match(line):
            raise QuickAction(f"nothing sent: the {label} has a line GitLab would run as a quick action: "
                              f"{line.strip()[:80]!r}. Reword it so no line starts with \"/\": put words before "
                              "it, or quote it inside backticks on the same line")


def _fail(message: str) -> None:
    raise ValidationError(message)


def _non_empty_string(value: object, name: str) -> str:
    if not isinstance(value, str) or not value:
        _fail(f"{name} must be a non-empty string")
    return value


def _mapping(document: dict[str, object], name: str) -> dict[str, object]:
    value = document.get(name)
    if not isinstance(value, dict):
        _fail(f"{name} must be an object")
    return value


def _scope_values(value: object, name: str, allowed: set[str] | None = None) -> list[str]:
    if not isinstance(value, list) or not value:
        _fail(f"{name} must be a non-empty list")
    for item in value:
        if not isinstance(item, str) or not item or "*" in item:
            _fail(f"{name} must name each entry explicitly")
        if allowed is not None and item not in allowed:
            _fail(f"unsupported {name} entry: {item}")
    return value


def _load_ledger(path: Path) -> dict[str, object]:
    if not path.exists():
        return {"schema_version": 1, "revision": 0, "operations": {}}
    ledger = load_json(path)
    require_schema(ledger)
    if not isinstance(ledger.get("revision"), int) or ledger["revision"] < 0:
        _fail("ledger revision must be a non-negative integer")
    if not isinstance(ledger.get("operations"), dict):
        _fail("ledger operations must be an object")
    if not isinstance(ledger.get("grants", {}), dict):
        _fail("ledger grants must be an object")
    return ledger


def add_grant(document: dict[str, object], ledger: dict[str, object]) -> dict[str, object]:
    require_schema(document)
    grant_id = _non_empty_string(document.get("grant_id"), "grant_id")
    repository = _non_empty_string(document.get("repository"), "repository")
    if "*" in repository:
        _fail("repository must be named explicitly")
    record = {
        "repository": repository,
        "merge_requests": _scope_values(document.get("merge_requests"), "merge_requests"),
        "operations": _scope_values(document.get("operations"), "operations", OPERATIONS),
        "source": _non_empty_string(document.get("source"), "source"),
        "revoked": False,
    }
    if "conditions" in document:
        record["conditions"] = _scope_values(document["conditions"], "conditions")
    if "head_sha" in document:
        record["head_sha"] = _non_empty_string(document["head_sha"], "head_sha")
    ledger.setdefault("grants", {})[grant_id] = record
    return {"valid": True, "grant_id": grant_id}


def revoke_grant(document: dict[str, object], ledger: dict[str, object]) -> dict[str, object]:
    require_schema(document)
    grant_id = _non_empty_string(document.get("grant_id"), "grant_id")
    if grant_id not in ledger.get("grants", {}):
        _fail("unknown grant")
    ledger["grants"][grant_id]["revoked"] = True
    return {"valid": True, "grant_id": grant_id}


def _target(document: dict[str, object]) -> str:
    if "target" not in document:
        _fail("a request needs a target (repository and merge_request): no grant covers one without it")
    target = _mapping(document, "target")
    repository = _non_empty_string(target.get("repository"), "target.repository")
    return "{}!{}".format(repository, _non_empty_string(target.get("merge_request"), "target.merge_request"))


def _authorize(document: dict[str, object], ledger: dict[str, object], operation: str) -> str:
    """Return the id of the grant that covers this request."""
    name = _target(document)
    target = document["target"]
    for grant_id, grant in ledger.get("grants", {}).items():
        if (
            not grant["revoked"]
            and operation in grant["operations"]
            and grant["repository"] == target["repository"]
            and target["merge_request"] in grant["merge_requests"]
            and grant.get("head_sha", document["remote"]["head_sha"]) == document["remote"]["head_sha"]
            and set(grant.get("conditions", [])) <= set(document.get("conditions_met", []))
        ):
            return grant_id
    _fail(f"no grant covers {operation} on {name} at this revision")


def _validate_request(document: dict[str, object], ledger: dict[str, object]) -> tuple[str, str, str, str]:
    require_schema(document)
    operation_id = _non_empty_string(document.get("operation_id"), "operation_id")
    operation = _non_empty_string(document.get("operation"), "operation")
    if operation not in OPERATIONS:
        _fail("unsupported operation")
    key = _non_empty_string(document.get("idempotency_key"), "idempotency_key")

    snapshot, remote = _mapping(document, "snapshot"), _mapping(document, "remote")
    for name in ("head_sha", "diff_version"):
        if not isinstance(snapshot.get(name), str) or not isinstance(remote.get(name), str):
            _fail(f"{name} must be a string")
    if snapshot["head_sha"] != remote["head_sha"]:
        _fail("stale head")
    if snapshot["diff_version"] != remote["diff_version"]:
        _fail("stale diff version")
    grant_id = _authorize(document, ledger, operation)
    body = document.get("body", "")
    if not isinstance(body, str):
        _fail(f"body of {operation_id} must be a string")
    no_quick_action(f"body of {operation_id}", body)
    if remote.get("mergeability") not in MERGEABILITY:
        _fail("invalid mergeability")
    if operation == "approve":
        reason = capability.review_only_reason()
        if reason:
            _fail(f"approval refused: {reason}")
        if remote["mergeability"] != "mergeable":
            _fail("approval requires mergeable remote")
    if operation == "inline-discussion":
        position = _mapping(document, "position")
        for name in ("base_sha", "start_sha", "head_sha"):
            _non_empty_string(position.get(name), f"position.{name}")
        normalize_repo_path(_non_empty_string(position.get("path"), "position.path"))
        if not isinstance(position.get("new_line"), int) or position["new_line"] <= 0:
            _fail("inline discussion requires a positive new_line")
        if position.get("commentable") is not True:
            _fail("inline discussion requires a commentable position")
    return operation_id, operation, key, grant_id


def _validate_entry(entry: object) -> dict[str, object]:
    if not isinstance(entry, dict):
        _fail("ledger operation must be an object")
    for field in ("operation_id", "idempotency_key", "state", "remote_object_id", "last_error"):
        if not isinstance(entry.get(field), str):
            _fail(f"ledger operation {field} must be a string")
    if entry["state"] not in STATES:
        _fail("invalid ledger operation state")
    return entry


def validate(document: dict[str, object], ledger: dict[str, object]) -> tuple[dict[str, object], bool]:
    """Answer attempt or skip. An "attempt" reserves the write until it is recorded."""
    operation_id, operation, key, grant_id = _validate_request(document, ledger)
    target = _target(document)

    def answer(next_action, state, reasons, changed):
        result = {"valid": True, "operation_id": operation_id, "next_action": next_action,
                  "reasons": reasons, "ledger_state": state, "grant_id": grant_id}
        return result, changed

    operations = ledger["operations"]
    assert isinstance(operations, dict)
    prior = operations.get(key)
    attempts = 1
    if prior is not None:
        entry = _validate_entry(prior)
        if (
            entry["operation_id"] != operation_id
            or entry.get("target", target) != target
            or entry.get("operation", operation) != operation
        ):
            _fail("idempotency key belongs to another operation")
        if entry["state"] == "confirmed":
            return answer("skip", "confirmed", ["already-confirmed"], False)
        if entry["state"] != "failed":
            _fail("an earlier attempt of this operation is {}: read the remote state, then "
                  "record it confirmed or failed".format(entry["state"]))
        attempts = int(entry.get("attempts") or 1) + 1
        if attempts > MAX_ATTEMPTS:
            _fail(f"this operation has failed {MAX_ATTEMPTS} times (last error: {entry['last_error'][:120]}): "
                  "stop retrying, read the remote state, and tell the user")
    existing = _mapping(document, "remote").get("existing_fingerprints", [])
    fingerprint = document.get("finding_fingerprint")
    if fingerprint and fingerprint in existing:
        return answer("skip", "none", ["already-raised"], False)
    operations[key] = {"operation_id": operation_id, "idempotency_key": key, "operation": operation,
                       "state": "intended", "remote_object_id": "", "last_error": "", "attempts": attempts,
                       "target": target}
    ledger["revision"] = ledger["revision"] + 1
    return answer("attempt", "intended", [], True)


def validate_document(document: dict[str, object], ledger: dict[str, object]) -> tuple[dict[str, object], bool]:
    """Validate one request, or every request in "operations" or none of them."""
    if "operations" not in document:
        return validate(document, ledger)
    items = document["operations"]
    if not isinstance(items, list) or not items:
        _fail("operations must be a non-empty list")
    shared = {name: document[name] for name in SHARED_FIELDS if name in document}
    for name in ("idempotency_key", "finding_fingerprint"):
        values = [item[name] for item in items if isinstance(item, dict) and item.get(name)]
        if len(values) != len(set(values)):
            _fail(f"{name} repeats within the batch")
    results, changed = [], False
    for item in items:
        if not isinstance(item, dict):
            _fail("each operation must be an object")
        result, item_changed = validate(dict(shared, **item), ledger)
        results.append(result)
        changed = changed or item_changed
    return {"valid": True, "results": results}, changed


def record(document: dict[str, object], ledger: dict[str, object]) -> dict[str, object]:
    require_schema(document)
    results = document.get("results")
    if not isinstance(results, list) or not results:
        _fail("results must be a non-empty list")
    for result in results:
        if not isinstance(result, dict):
            _fail("each result must be an object")
        key = _non_empty_string(result.get("idempotency_key"), "idempotency_key")
        if key not in ledger["operations"]:
            _fail(f"unknown operation: {key}")
        entry = _validate_entry(ledger["operations"][key])
        state = result.get("state")
        if state != entry["state"] and state not in TRANSITIONS[entry["state"]]:
            _fail(f"{key} cannot move from {entry['state']} to {state}")
        if state == "confirmed":
            remote_id = _non_empty_string(result.get("remote_object_id"), "remote_object_id")
            if entry["state"] == "confirmed" and entry["remote_object_id"] != remote_id:
                _fail(f"{key} is already confirmed as another object")
            entry["remote_object_id"] = remote_id
        entry["state"] = state
        entry["last_error"] = str(result.get("last_error", ""))
    ledger["revision"] = ledger["revision"] + 1
    return {"valid": True, "unresolved": unresolved(ledger)}


def unresolved(ledger: dict[str, object]) -> list[dict[str, object]]:
    return [entry for entry in ledger["operations"].values() if entry["state"] != "confirmed"]


def _refuse_connector_approval(document: dict[str, object]) -> None:
    """This command sees only what the reviewer typed, never the computed gates and evidence."""
    items = document.get("operations", [document])
    if isinstance(items, list) and any(isinstance(i, dict) and i.get("operation") == "approve" for i in items):
        _fail("approval refused: a connector write cannot be checked against the computed gates and evidence; "
              "approve only with publish.py")


def _require_bodies(document: dict[str, object]) -> None:
    """A connector note is checked for quick actions only when its text is given."""
    items = document.get("operations", [document])
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and item.get("operation") in NOTES:
            body = item.get("body")
            if not isinstance(body, str) or not body.strip():
                _fail(f"nothing sent: a {item['operation']} needs its text as a non-empty string \"body\"")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("grant", "revoke", "validate", "record", "status"):
        command = commands.add_parser(name)
        if name != "status":
            command.add_argument("--input", type=Path, required=True)
        command.add_argument("--ledger", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        with file_lock(args.ledger):
            ledger = _load_ledger(args.ledger)
            changed = True
            if args.command == "status":
                result, changed = {"valid": True, "unresolved": unresolved(ledger)}, False
            elif args.command == "validate":
                document = load_json(args.input)
                _refuse_connector_approval(document)
                _require_bodies(document)
                result, changed = validate_document(document, ledger)
            else:
                handler = {"grant": add_grant, "revoke": revoke_grant, "record": record}[args.command]
                result = handler(load_json(args.input), ledger)
            if changed:
                atomic_write_json(args.ledger, ledger)
        sys.stdout.buffer.write(canonical_json_bytes(result) + b"\n")
        return 0
    except LockedError:
        sys.stderr.write("ledger is locked\n")
        return 4
    except IncompatibleSchemaError as error:
        sys.stderr.write(f"{error}\n")
        return 3
    except ValidationError as error:
        sys.stderr.write(f"{error}\n")
        return 2
    except Exception as error:
        sys.stderr.write(f"{error}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
