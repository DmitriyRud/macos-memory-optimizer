"""scripts/check-secrets.sh and the pre-commit hook, in temporary repositories only.

Values the scanner must flag are assembled at run time, so this file stays clean itself.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNER = ROOT / "scripts" / "check-secrets.sh"
HOOK = ROOT / ".githooks" / "pre-commit"

# Same shape as the token that once leaked, but not that token.
TOKEN = "-".join(("1a2b3c4d", "0123456789abcdef" + "0123"))
FAKE_LETTER = "00000000-0000000000000000000a"
FAKE_ZEROS = "00000000-00000000000000000000"
KEY_HEADERS = tuple(f"-----BEGIN {kind}PRIVATE" + " KEY-----" for kind in ("", "RSA ", "OPENSSH "))


class CheckSecretsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.stage("base.txt", "one\ntwo\n")
        self.git("commit", "-qm", "base")

    def run_cmd(self, *argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603
            argv, cwd=self.repo, env=self.env, capture_output=True, text=True, check=False
        )

    def git(self, *args: str) -> None:
        result = self.run_cmd("git", *args)
        self.assertEqual(result.returncode, 0, result.stderr)

    def stage(self, name: str, content: str) -> None:
        (self.repo / name).write_text(content, encoding="utf-8")
        self.git("add", name)

    def scan(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.run_cmd(str(SCANNER), *args)

    def assert_flagged(self, content: str, location: str, secret: str) -> None:
        self.stage("new file.txt", content)
        result = self.scan("staged")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(location, result.stdout)
        self.assertNotIn(secret, result.stdout + result.stderr)

    def assert_clean(self, content: str) -> None:
        self.stage("new file.txt", content)
        result = self.scan("staged")
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)

    def test_token_is_flagged_without_printing_it(self) -> None:
        for value in (TOKEN, TOKEN.upper(), f"{FAKE_ZEROS} {TOKEN}"):
            with self.subTest(value=value):
                self.assert_flagged(f"ok\nvalue {value}\n", "new file.txt:2:", value)

    def test_placeholders_pass(self) -> None:
        for value in (FAKE_LETTER, FAKE_ZEROS):
            for content in (f"{value}\n", f'token = "{value}"\n', f'{{"token": "{value}"}}\n'):
                with self.subTest(content=content):
                    self.assert_clean(content)

    def test_private_key_header_is_flagged(self) -> None:
        for header in KEY_HEADERS:
            with self.subTest(header=header):
                self.assert_flagged(f"{header}\n", "new file.txt:1:", header)

    def test_secret_assignments(self) -> None:
        value = "correct-horse-" + "battery"
        for prefix in ("password = ", "API_KEY: ", '"client_secret": ', "token: str = "):
            for quote in "\"'":
                with self.subTest(prefix=prefix, quote=quote):
                    self.assert_flagged(f"{prefix}{quote}{value}{quote}\n", ":1:", value)
        self.assert_clean('password = "short"\ntoken = make_token(now)\npassword = ""\n')

    def test_clean_diff_and_empty_index_pass(self) -> None:
        self.assertEqual(self.scan("staged").returncode, 0)
        self.assert_clean("plain text\n")

    def test_removed_lines_are_ignored(self) -> None:
        self.stage("base.txt", f"{TOKEN}\n")
        self.git("commit", "-qm", "add")
        self.stage("base.txt", "gone\n")
        self.assertEqual(self.scan("staged").returncode, 0)

    def test_added_line_that_looks_like_a_header(self) -> None:
        self.assert_flagged(f"++ b/other\n{TOKEN}\n", "new file.txt:2:", TOKEN)

    def test_range_mode(self) -> None:
        self.stage("base.txt", f"one\ntwo\n{TOKEN}\n")
        self.git("commit", "-qm", "add")
        result = self.scan("range", "HEAD~1..HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn("base.txt:3:", result.stdout)
        self.assertEqual(self.scan("range", "HEAD..HEAD").returncode, 0)

    def test_errors_do_not_look_clean(self) -> None:
        for args in ((), ("other",), ("range",), ("range", "HEAD"), ("range", "missing..HEAD")):
            with self.subTest(args=args):
                self.assertEqual(self.scan(*args).returncode, 2)

    def test_pre_commit_hook(self) -> None:
        for source in (SCANNER, HOOK):
            target = self.repo / source.relative_to(ROOT)
            target.parent.mkdir()
            shutil.copy(source, target)
        self.git("config", "core.hooksPath", ".githooks")
        self.stage("value.txt", f"{TOKEN}\n")
        blocked = self.run_cmd("git", "commit", "-qm", "secret")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("value.txt:1:", blocked.stderr)
        self.assertNotIn(TOKEN, blocked.stderr)
        self.stage("value.txt", f"{FAKE_LETTER}\n")
        self.git("commit", "-qm", "placeholder")


if __name__ == "__main__":
    unittest.main()
