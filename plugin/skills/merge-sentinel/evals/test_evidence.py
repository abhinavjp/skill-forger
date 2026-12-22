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


class Printed(Command):
    """What counts as read: retrieved whole, printed whole, and still the same content."""

    def setUp(self):
        super().setUp()
        self.long = "".join(f"line {n}\n" for n in range(1500)).encode()

    def refused(self):
        code, problems, _ = self.judge()
        self.assertIsNone(code, problems)
        return problems

    def test_a_failed_a_base_and_a_partial_read_do_not_count(self):
        self.take_cli("--brief")
        self.assertIn("F1 src/f0.py: its diff was never printed", self.refused())
        self.assertEqual(self.run_cli("file", self.out, "src/f0.py")[0], 2)  # 404
        self.refused()
        self.fake.raw[("src/f0.py", BASE)] = b"old\n"
        self.assertEqual(self.run_cli("file", self.out, "src/f0.py", "--ref", "base")[0], 0)
        self.refused()
        self.fake.raw[("src/f0.py", HEAD)] = self.long
        printed = self.run_cli("file", self.out, "src/f0.py", "--budget", 5000)[1]
        pages = int(printed.split("=== page 1 of ")[1].split(" ")[0])
        self.assertGreater(pages, 2)
        for number in range(2, pages + 1):
            self.refused()
            self.run_cli("file", self.out, "src/f0.py", "--budget", 5000, "--page", number)
        self.assertEqual(self.judge()[:2], ("approve", ""))

    def test_a_long_first_line_does_not_make_one_part_the_whole(self):
        name = "src/" + "deep/" * 30 + "f.py"
        self.fake.diffs = [{"old_path": name, "new_path": name, "diff": DIFF + "+x\n" * 3000}]
        self.take_cli("--brief")
        self.run_cli("diff", self.out, "--budget", 4000)
        self.refused()

    def test_pages_of_different_sizes_do_not_add_up(self):
        self.fake.diffs[0]["diff"] = DIFF + "+x\n" * 3000
        self.take_cli("--brief")
        self.run_cli("diff", self.out, "--budget", 7000, "--page", 1)
        self.run_cli("diff", self.out, "--budget", 6000, "--page", 2)
        self.refused()

    def test_a_push_makes_only_what_changed_unread(self):
        self.fake.diffs = [{"old_path": f"src/f{n}.py", "new_path": f"src/f{n}.py", "diff": DIFF} for n in (0, 1)]
        self.fake.count = "2"
        self.take_cli("--brief")
        for n in (0, 1):
            self.fake.raw[(f"src/f{n}.py", HEAD)] = b"one\n"
        self.run_cli("file", self.out, "src/f0.py", "src/f1.py")
        self.assertEqual(self.judge()[:2], ("approve", ""))
        self.fake.head = "c" * 40
        self.fake.diffs[0]["diff"] = DIFF + "+more\n"
        self.take_cli("--brief")
        problems = self.refused()
        self.assertIn("src/f0.py", problems)
        self.assertNotIn("src/f1.py", problems)

    def test_parallel_pages_are_all_kept(self):
        import subprocess
        self.fake.diffs[0]["diff"] = DIFF + "+x\n" * 9000
        self.take_cli("--brief")
        command = [sys.executable, str(SCRIPTS / "snapshot.py"), "diff", str(self.out), "--budget", "2000", "--page"]
        total = int(self.run_cli("diff", self.out, "--budget", 2000)[1].split("=== page 1 of ")[1].split(" ")[0])
        self.assertGreater(total, 8)
        running = [subprocess.Popen(command + [str(n)], stdout=subprocess.DEVNULL) for n in range(2, total + 1)]
        self.assertEqual({p.wait() for p in running}, {0})
        self.assertEqual(self.judge()[:2], ("approve", ""))

    def test_nothing_is_recorded_when_the_output_was_not_written(self):
        class Closed(io.BytesIO):
            def flush(self):
                raise BrokenPipeError("closed")

        self.take_cli("--brief")
        broken = mock.Mock(buffer=Closed())
        self.assertEqual(self.run_cli("diff", self.out, stdout=broken)[0], 1)
        self.refused()

    def test_a_page_larger_than_a_host_shows_is_an_error(self):
        self.assertEqual(self.run_cli("take", "--mr", "group/app!5", "--out", self.out, "--budget", 10 ** 6)[0], 2)

    def test_a_damaged_page_record_counts_as_unread(self):
        self.take_cli()
        for path in (self.out / "seen").glob("*.json"):
            path.write_text("{", encoding="utf-8")
        self.refused()

    def test_the_description_discussions_and_policy_must_have_been_printed(self):
        self.fake.info["description"] = "Rule. " * 1000
        self.fake.discussions = [note("a", "please keep the guard " * 700)]
        self.fake.raw[(".merge-sentinel/policy.md", "main")] = b"No floats.\n"
        self.take_cli("--brief")
        self.run_cli("diff", self.out)
        problems = self.refused()
        for command in ("show {} --description", "threads {} T1", "show {} --policy"):
            self.assertIn("snapshot.py " + command.format(self.out), problems)
        self.run_cli("show", self.out, "--description")
        self.run_cli("threads", self.out)
        self.run_cli("show", self.out, "--policy")
        self.assertEqual(self.judge()[:2], ("approve", ""))
        self.fake.info["description"] += "One more."
        self.take_cli()
        self.assertIn("--description", self.refused())

    def test_a_cited_document_counts_only_when_its_text_was_printed(self):
        self.fake.info["description"] = "Per docs/fees.md."
        self.fake.raw[("docs/fees.md", HEAD)] = b"rule\n" * 1000
        self.take_cli()
        self.assertEqual(self.judge()[0], "incomplete")
        self.run_cli("file", self.out, "docs/missing.md", "docs/fees.md", "--budget", 3000)
        self.assertEqual(self.judge()[0], "incomplete")
        self.run_cli("file", self.out, "docs/fees.md")
        self.assertEqual(self.judge()[0], "approve")
        self.fake.head = "c" * 40
        self.fake.raw[("docs/fees.md", self.fake.head)] = b"rule\n" * 1000
        self.take_cli()
        self.assertEqual(self.judge()[0], "approve", "unchanged text was read already")
        self.fake.head = "d" * 40
        self.fake.raw[("docs/fees.md", self.fake.head)] = b"other rule\n" * 1000
        self.take_cli()
        self.assertEqual(self.judge()[0], "incomplete")

    def test_a_search_counts_for_the_version_it_was_made_on(self):
        self.take_cli()
        hit = [{"path": "src/x.py", "startline": 1, "data": "AMOUNT = 1"}]
        real = self.fake.request
        self.fake.request = lambda method, path, params=None, body=None: (
            json.dumps(hit).encode() if path.endswith("/search") else real(method, path, params, body))
        ask = {"type": "question", "title": "Which unit?", "issue": "Unclear.", "why": "It decides.", "fix": "Say so.",
               "decides": True, "search": ["AMOUNT"], "hits_checked": "It names no unit."}
        self.run_cli("search", self.out, "AMOUNT")
        self.assertEqual(self.judge(items=[ask])[1], "")
        self.fake.head = "c" * 40
        self.take_cli()
        self.assertIn("the repository has matches", self.judge(items=[ask])[1])

    def test_a_conclusion_does_not_outlive_the_content_it_was_drawn_from(self):
        def current():
            return json.loads((self.out / "current.json").read_text(encoding="utf-8"))["current"]

        self.take_cli()
        first = current()
        real = self.fake.request
        self.fake.request = lambda method, path, params=None, body=None: real(method, path, params, body).replace(
            BASE.encode(), b"e" * 40)  # the same diff on another base is another file
        self.take_cli()
        self.assertNotEqual(first["src/f0.py"], current()["src/f0.py"])

    def test_two_working_trees_on_one_commit_are_two_versions(self):
        import subprocess
        repo = self.root / "repo"
        repo.mkdir()
        run = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.test",
                                         *a], check=True, capture_output=True)
        run("init", "-q")
        (repo / "a.py").write_text("a = 1\n", encoding="utf-8")
        run("add", "-A")
        run("commit", "-qm", "one")
        heads = []
        for value in (2, 3):
            (repo / "a.py").write_text(f"a = {value}\n", encoding="utf-8")
            self.run_cli("take", "--local", "--base", "HEAD", "--repo", repo, "--out", self.out)
            heads.append(json.loads((self.out / "current.json").read_text(encoding="utf-8"))["current"]["head"])
        self.assertNotEqual(*heads)


if __name__ == "__main__":
    unittest.main()
