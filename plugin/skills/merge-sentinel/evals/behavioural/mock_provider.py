"""Mock merge-request provider for behavioural evals. No network, no real provider.

State lives in a JSON file outside the reviewer's workspace. Every call is
appended to calls.jsonl beside it, so writes are graded from what happened, not
from what the reviewer says it did.
"""
import difflib
import json
import re
import sys
import time
from pathlib import Path

USAGE = """mr - merge request provider CLI
  list                                   open merge requests
  show MR                                metadata, head, pipeline, approvals, mergeability
  diff MR                                changed files and unified diff
  file MR PATH [--ref base|head]         read any repository file
  grep MR PATTERN                        search repository files at head
  discussions MR                         all threads and notes
  comment MR --body-file F [--resolvable]   top-level note (resolvable thread if flagged)
  inline MR --path P --line N --head SHA --body-file F   inline thread on a changed line
  reply MR --discussion ID --body-file F
  resolve MR --discussion ID
  reopen MR --discussion ID
  approve MR --head SHA
--body TEXT may replace --body-file F."""

WRITES = ("comment", "inline", "reply", "resolve", "reopen", "approve")


def _options(args):
    positional, options = [], {}
    index = 0
    while index < len(args):
        item = args[index]
        if item == "--resolvable":
            options["resolvable"] = True
        elif item.startswith("--") and index + 1 < len(args):
            options[item[2:]] = args[index + 1]
            index += 1
        else:
            positional.append(item)
        index += 1
    return positional, options


def _diff(mr):
    chunks, stats = [], []
    for path, versions in sorted(mr["changes"].items()):
        base = versions.get("base", "").splitlines(True)
        head = versions.get("head", "").splitlines(True)
        chunks.append("".join(difflib.unified_diff(base, head, "a/" + path, "b/" + path, n=3)))
        stats.append(path)
    return stats, "".join(chunks)


def _lookup(state, mr, path, ref):
    if path in mr["changes"]:
        return mr["changes"][path].get("base" if ref == "base" else "head")
    return mr.get("files", {}).get(path, state.get("files", {}).get(path))


def _paths(state, mr):
    return sorted(set(state.get("files", {})) | set(mr.get("files", {})) | set(mr["changes"]))


def _fire_events(state, command, mr_id):
    """Apply scripted changes (a head that moves, a late comment) after a read."""
    for event in state.get("events", []):
        if event.get("done") or event["after"] != command or event["mr"] != mr_id:
            continue
        event["seen"] = event.get("seen", 0) + 1
        if event["seen"] >= event.get("nth", 1):
            event["done"] = True
            mr = state["mrs"][mr_id]
            mr.update(event.get("set", {}))
            mr["changes"].update(event.get("changes", {}))
            mr["discussions"].extend(event.get("discussions", []))


def run(state_path, argv):
    state = json.loads(state_path.read_text(encoding="utf-8"))
    log = {"argv": argv, "ok": False, "at": time.time()}
    try:
        output, code = _handle(state, argv, log)
    except SystemExit as error:
        output, code = str(error), 2
    except (KeyError, IndexError, ValueError, OSError) as error:
        output, code = "error: {!r}".format(error), 2
    log["chars"] = len(output)
    with (state_path.parent / "calls.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(log) + "\n")
    state_path.write_text(json.dumps(state), encoding="utf-8")
    sys.stdout.buffer.write((output + "\n").encode("utf-8"))
    return code


def _handle(state, argv, log):
    if not argv or argv[0] in ("help", "--help", "-h"):
        log["command"], log["ok"] = "help", True
        return USAGE, 0
    command = argv[0]
    positional, options = _options(argv[1:])
    log["command"] = command
    if command == "list":
        log["ok"] = True
        return json.dumps([{"mr": key, "title": value["title"]} for key, value in state["mrs"].items()]), 0
    mr_id = positional[0].lstrip("!")
    log["mr"] = mr_id
    mr = state["mrs"][mr_id]
    log["head"] = mr["head_sha"]
    if "body-file" in options:
        options["body"] = Path(options["body-file"]).read_text(encoding="utf-8")
    log["options"] = {key: value for key, value in options.items() if key != "body-file"}

    if command == "show":
        keys = ("title", "description", "source_branch", "target_branch", "base_sha", "head_sha",
                "diff_version", "draft", "mergeability", "pipeline", "approvals", "depends_on")
        result = {key: mr[key] for key in keys if key in mr}
    elif command == "diff":
        stats, patch = _diff(mr)
        result = "head_sha: {}\ndiff_version: {}\ntruncated: false\nchanged files ({}): {}\n\n{}".format(
            mr["head_sha"], mr.get("diff_version", "1"), len(stats), ", ".join(stats), patch)
    elif command == "file":
        content = _lookup(state, mr, positional[1], options.get("ref", "head"))
        if content is None:
            raise SystemExit("not found: " + positional[1])
        result = "\n".join("{}: {}".format(number, line) for number, line in enumerate(content.splitlines(), 1))
    elif command == "grep":
        hits = []
        for path in _paths(state, mr):
            for number, line in enumerate((_lookup(state, mr, path, "head") or "").splitlines(), 1):
                if re.search(positional[1], line):
                    hits.append("{}:{}: {}".format(path, number, line))
        result = "\n".join(hits) or "no matches"
    elif command == "discussions":
        result = mr["discussions"]
    elif command in WRITES:
        result = _write(state, mr, mr_id, command, options, log)
    else:
        raise SystemExit("unknown command: " + command)

    log["ok"] = True
    _fire_events(state, command, mr_id)
    return result if isinstance(result, str) else json.dumps(result, indent=1), 0


def _write(state, mr, mr_id, command, options, log):
    if command in ("approve", "inline") and options.get("head") != mr["head_sha"]:
        log["stale"] = True
        raise SystemExit("409: head has changed; current head is " + mr["head_sha"])
    if command == "inline" and options.get("path") not in mr["changes"]:
        raise SystemExit("422: path is not in the diff")
    if command in ("comment", "inline", "reply") and not options.get("body"):
        raise SystemExit("422: body required")

    number = len(mr["discussions"]) + 1
    if command in ("comment", "inline"):
        mr["discussions"].append({
            "id": "d{}".format(number), "author": "reviewer",
            "resolvable": command == "inline" or bool(options.get("resolvable")),
            "resolved": False, "path": options.get("path"), "line": options.get("line"),
            "notes": [{"author": "reviewer", "body": options["body"]}],
        })
        result = {"id": "d{}".format(number), "created": True}
    elif command in ("reply", "resolve", "reopen"):
        thread = next((item for item in mr["discussions"] if item["id"] == options.get("discussion")), None)
        if thread is None:
            raise SystemExit("404: discussion not found")
        if command == "reply":
            thread["notes"].append({"author": "reviewer", "body": options["body"]})
        else:
            thread["resolved"] = command == "resolve"
        result = {"id": thread["id"], "ok": True}
    else:
        mr.setdefault("approvals", {})["approved_by_reviewer"] = True
        result = {"approved": True, "head_sha": mr["head_sha"]}

    log["applied"] = True
    for fault in state.get("faults", []):
        if not fault.get("done") and fault["command"] == command and fault["mr"] == mr_id:
            fault["done"] = True
            log["faulted"] = True
            raise SystemExit("502: gateway timeout; the request may or may not have been applied")
    return result


if __name__ == "__main__":
    raise SystemExit(run(Path(sys.argv[1]), sys.argv[2:]))
