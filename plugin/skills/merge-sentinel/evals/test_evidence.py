"""A result may only rest on evidence that was fetched whole and put in front of the reviewer."""
from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import snapshot as cli  # noqa: E402
from reviewlib import gitlab, snapshot, verdict  # noqa: E402
from test_snapshot import BASE, DIFF, HEAD, Base, Fake, note  # noqa: E402,F401


class Command(Base):
    """Runs the real snapshot command in this process, against the fake server."""

    def setUp(self):
        super().setUp()
        self.fake = Fake()
        self.fake.info = {"description": "Plain."}
        real = self.fake.request

        def request(method, path, params=None, body=None):
            data = real(method, path, params, body)
            if method == "GET" and "/merge_requests/" in path and path.rsplit("/", 1)[1].isdigit():
                data = json.dumps(dict(json.loads(data), **self.fake.info)).encode()
            return data

        self.fake.request = request

    def run_cli(self, *argv, stdout=None):
        """(exit status, printed, errors)."""
        out, err = stdout or io.TextIOWrapper(io.BytesIO(), encoding="utf-8"), io.StringIO()
        with mock.patch.object(cli, "connect", lambda *a: self.fake), mock.patch.object(sys, "stdout", out), \
                mock.patch.object(sys, "stderr", err):
            status = cli.main([str(a) for a in argv])
        return status, "" if stdout else out.buffer.getvalue().decode("utf-8"), err.getvalue()

    def take_cli(self, *extra):
        return self.run_cli("take", "--mr", "group/app!5", "--out", self.out, *extra)

    def judge(self, out=None, **batch):
        """(code verdict or None, problems, result)."""
        batch = dict({"snapshot": str(out or self.out), "relies_on": [], "items": []}, **batch)
        results, problems = verdict.evaluate([batch], lambda state: self.fake)
        return (results[0]["code_verdict"] if results else None), "\n".join(problems), (results or [None])[0]


class Finished(Command):
    def test_a_complete_take_gives_a_result(self):
        self.assertEqual(self.take_cli()[0], 0)
        self.assertEqual(self.judge()[:2], ("approve", ""))

    def test_a_take_that_stopped_half_way_gives_no_result(self):
        real = self.fake.request

        def second_missing(method, path, params=None, body=None):
            if path.endswith("/merge_requests/6"):
                raise gitlab.TransportError("missing", 404)
            return real(method, path, params, body)

        self.fake.request = second_missing
        root = self.root / "both"
        self.assertEqual(self.run_cli("take", "--mr", "group/app!5", "--mr", "group/app!6", "--out", root)[0], 2)
        first = root / "group_app_5"
        verdict_, problems, _ = self.judge(first)
        self.assertIsNone(verdict_)
        self.assertIn("take did not finish", problems)
        self.assertIn(f"snapshot.py take --mr group/app!5 --host gitlab.test --out {first}", problems)
        self.assertIn("take did not finish", self.run_cli("index", first)[1])
        self.assertEqual(self.run_cli("take", "--mr", "group/app!5", "--out", first)[0], 0)
        self.assertEqual(self.judge(first)[:2], ("approve", ""))

    def test_a_retake_after_an_unfinished_one_prints_everything(self):
        snapshot.fetch(self.fake, "group/app!5", self.out)  # stored, never printed
        text = self.take_cli()[1]
        self.assertNotIn("Since the last snapshot", text)
        self.assertIn("+added", text)
        self.assertIn("Since the last snapshot", self.take_cli()[1])

    def test_a_missing_or_damaged_record_is_refused_and_a_retake_repairs_it(self):
        for name in ("take.json", "sources.json", "snapshot.json"):
            for damage in (None, "", "{", "[]", '{"schema_version": 99, "complete": false, "finished": true}'):
                self.take_cli()
                if damage is None:
                    (self.out / name).unlink()
                else:
                    (self.out / name).write_text(damage, encoding="utf-8")
                with self.subTest(name=name, damage=damage):
                    verdict_, problems, _ = self.judge()
                    self.assertIsNone(verdict_)
                    self.assertIn("snapshot.py take", problems)
                    self.assertEqual(self.take_cli()[0], 0)
                    self.assertEqual(self.judge()[:2], ("approve", ""))

    def test_a_connection_cut_inside_an_answer_is_a_transport_error(self):
        import http.client

        class Cut:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                raise http.client.IncompleteRead(b"{")

        transport = gitlab.RestTransport("gitlab.test", "t")
        transport._open = lambda *a, **k: Cut()
        with self.assertRaises(gitlab.TransportError):
            transport.request("GET", "x")
        transport.request = lambda *a, **k: b"<html>sign in</html>"
        with self.assertRaises(gitlab.TransportError):
            transport.get_json("x")


if __name__ == "__main__":
    unittest.main()
