"""Compute the review result from typed items. Run it for every review; it writes nothing.

    verdict.py --input REVIEW [--host H] [--token-env NAME | --glab]

REVIEW: {"rounds": [{"snapshot": "DIR", "items": [...], "unread": ["path: why"]}]}
Item types are listed in reviewlib/verdict.py. Rounds in one file are one delivery
group. A refused item prints why; fix every listed item and run it again.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from reviewlib import verdict
from reviewlib.gitlab import connect
from reviewlib.models import ValidationError, load_json


def connector(args):
    def _connect(state):
        return connect(args.host or state.get("host") or None, args.token_env, args.glab)
    return _connect


def rounds_of(document: object) -> list:
    if not isinstance(document, dict):
        raise ValidationError("the input must be an object")
    rounds = document.get("rounds") or [document]
    if not isinstance(rounds, list):
        raise ValidationError("rounds must be a list")
    return rounds


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--host")
    parser.add_argument("--token-env")
    parser.add_argument("--glab", action="store_true")
    args = parser.parse_args(argv)
    try:
        results, problems = verdict.evaluate(rounds_of(load_json(args.input)), connector(args))
    except ValidationError as error:
        sys.stderr.write(f"{error}\n")
        return 2
    if problems:
        text = "REFUSED, no result yet. Fix every item below and run the same command again.\n" + "\n".join(problems)
        sys.stdout.buffer.write(text.encode("utf-8") + b"\n")
        return 2
    text = "\n\n".join(verdict.render(r) for r in results)
    sys.stdout.buffer.write(text.encode("utf-8") + b"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
