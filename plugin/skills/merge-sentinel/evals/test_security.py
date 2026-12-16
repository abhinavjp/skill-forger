"""Release security and integrity checks for Merge Sentinel runtime assets."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import unittest
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
RUNTIME_GLOBS = ("SKILL.md", "agents/openai.yaml", "scripts/**/*.py", "references/*.md")
FORBIDDEN_IMPORTS = {"requests", "httpx", "urllib.request", "socket", "aiohttp"}
PERSONAL_PATH = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]", re.IGNORECASE)
CREDENTIAL_PATTERN = re.compile(
    r"(?i)(?:api[_-]?key|access[_-]?token|secret|password|private[_-]?key)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{12,}"
)


def runtime_files() -> list[Path]:
    files = {SKILL_ROOT / "SKILL.md", SKILL_ROOT / "agents" / "openai.yaml"}
    files.update(SCRIPTS_DIR.rglob("*.py"))
    files.update((SKILL_ROOT / "references").glob("*.md"))
    return sorted(files, key=lambda path: path.relative_to(SKILL_ROOT).as_posix())


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)
    return modules


class SecurityTests(unittest.TestCase):
    def test_only_stdlib_imports(self) -> None:
        stdlib = getattr(__import__("sys"), "stdlib_module_names")
        allowed_local = {"reviewlib", "validate_publication"}
        for path in SCRIPTS_DIR.rglob("*.py"):
            for module in imported_modules(path):
                root = module.split(".", 1)[0]
                self.assertTrue(
                    root in stdlib or root in allowed_local,
                    f"non-stdlib import {module!r} in {path.relative_to(SKILL_ROOT)}",
                )

    def test_network_access_is_confined_to_the_gitlab_transport(self) -> None:
        transport = SCRIPTS_DIR / "reviewlib" / "gitlab.py"
        for path in SCRIPTS_DIR.rglob("*.py"):
            found = imported_modules(path) & FORBIDDEN_IMPORTS
            if path == transport:
                self.assertEqual(found, {"urllib.request"})
            else:
                self.assertFalse(found, f"network import in {path.relative_to(SKILL_ROOT)}: {found}")
        source = transport.read_text(encoding="utf-8")
        self.assertIn("build_opener(_NoRedirect)", source)
        self.assertNotIn("urlopen", source)

    def test_subprocesses_run_only_git_and_glab_without_a_shell(self) -> None:
        allowed = {"anchors.py", "gitlab.py", "snapshot.py"}
        for path in SCRIPTS_DIR.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("shell=True", source)
            self.assertNotIn("os.system", source)
            if "subprocess" not in imported_modules(path):
                continue
            self.assertIn(path.name, allowed)
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Call) and ast.unparse(node.func) == "subprocess.run":
                    command = node.args[0]
                    if isinstance(command, ast.List):
                        self.assertIn(command.elts[0].value, ("git", "glab"))
                    else:
                        self.assertIn('command = ["glab", "api"', source)

    def test_no_absolute_personal_paths_in_runtime_content(self) -> None:
        for path in runtime_files():
            self.assertIsNone(
                PERSONAL_PATH.search(path.read_text(encoding="utf-8")),
                f"absolute personal path in {path.relative_to(SKILL_ROOT)}",
            )

    def test_no_credential_patterns(self) -> None:
        for path in runtime_files():
            self.assertIsNone(
                CREDENTIAL_PATTERN.search(path.read_text(encoding="utf-8")),
                f"possible credential in {path.relative_to(SKILL_ROOT)}",
            )

    def test_runtime_files_match_release_manifest(self) -> None:
        manifest_path = SKILL_ROOT / "release-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["skill_version"], "0.2.0")
        self.assertEqual(manifest["controller_version"], "0.2.0")
        self.assertEqual(manifest["schema_versions"], [1])
        expected = {
            path.relative_to(SKILL_ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in runtime_files()
        }
        self.assertEqual(manifest["files"], expected)


if __name__ == "__main__":
    unittest.main()
