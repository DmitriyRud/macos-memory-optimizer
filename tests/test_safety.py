"""Safety-Policy.md: closed allowlist, no forbidden operation, no hard-coded private data."""

import ast
import unittest

from helpers import FORBIDDEN_PREFIXES, ROOT
from mmo.envelope import SchemaError, metric
from mmo.redact import Redactor
from mmo.runner import PolicyViolation, check_argv

SRC = ROOT / "src" / "mmo"


class Allowlist(unittest.TestCase):
    def test_forbidden_operations_are_rejected(self):
        for prefix in FORBIDDEN_PREFIXES:
            argv = list(prefix) + ["gui/501/com.x"]
            with self.subTest(argv=argv), self.assertRaises(PolicyViolation):
                check_argv(argv)

    def test_state_changing_variants_of_allowed_tools_are_rejected(self):
        for argv in (
            ["sysctl", "-w", "vm.swapusage=1"],
            ["sysctl", "kern.x=1"],
            ["launchctl", "disable", "gui/501/com.x"],
            ["launchctl", "bootout", "gui/501/com.x"],
            ["launchctl", "print-disabled", "gui/501/com.x"],
            ["launchctl", "print", "user/501; rm -rf /"],
            ["pluginkit", "-m"],
            ["footprint", "-p", "1"],
            ["ps", "-axo", "pid=,args="],
            ["codesign", "--remove-signature", "/x"],
            ["codesign", "-s", "-", "/x"],
            ["sh", "-c", "true"],
            ["/bin/launchctl", "print", "system"],
            ["pgrep", "-f", "x"],
            ["pgrep", "-a", "-f", "x"],
            ["pgrep", "-P", "1", "-f", "x"],
            ["pgrep", "-P", "abc", "-f", "runner"],
            ["ollama", "serve"],
            ["ollama", "run", "qwen3.5:4b"],
            ["ollama", "stop", "other"],
        ):
            with self.subTest(argv=argv), self.assertRaises(PolicyViolation):
                check_argv(argv)

    def test_read_only_calls_are_allowed(self):
        for argv in (["sysctl", "hw.pagesize", "vm.swapusage"], ["vm_stat"], ["sw_vers"],
                     ["footprint", "--sysFootprint"], ["launchctl", "print", "gui/501"],
                     ["launchctl", "print-disabled", "system"],
                     ["launchctl", "print", "system/com.apple.x"],
                     ["ps", "-axo", "pid=,rss=,lstart="], ["codesign", "-dvvv", "/bin/ls"],
                     ["pgrep", "-a", "-f", r"(^|/)ollama serve$"],
                     ["pgrep", "-a", "-f", r"^(/Users/[^/]+)?/Applications/Google Chrome\.app/"],
                     ["pgrep", "-P", "900", "-f", "runner"],
                     ["ollama", "ps"], ["ollama", "--version"],
                     ["ollama", "stop", "qwen3.5:4b"]):
            check_argv(argv)


class SourceScan(unittest.TestCase):
    def sources(self):
        return {p.name: p.read_text() for p in SRC.glob("*.py")}

    def test_subprocess_only_in_runner(self):
        for name, text in self.sources().items():
            if name == "runner.py":
                continue
            self.assertNotRegex(text, r"\bimport subprocess\b|\bsubprocess\.", name)
            self.assertNotRegex(text, r"os\.system|os\.popen|os\.exec|os\.spawn|os\.kill", name)

    def test_changes_go_only_through_the_executor(self):
        for name, text in self.sources().items():
            if name not in ("runner.py", "cli.py"):
                self.assertNotIn("LaunchctlChanger", text, name)
            if name not in ("cli.py", "executor.py"):
                self.assertNotRegex(text, r"\bchanger\b", name)
        self.assertEqual(self.sources()["cli.py"].count("ctx.changer"), 1)

    def test_no_writes_to_files_in_package(self):
        for name, text in self.sources().items():
            if name == "history.py":
                continue
            self.assertNotRegex(text, r"open\([^)]*['\"][wa]b?['\"]", name)
            self.assertNotRegex(text, r"\.write_text\(|\.write_bytes\(|os\.remove|shutil", name)

    def test_no_write_or_unlisted_native_calls_by_ast(self):
        """F-17: AST check that survives modes like 'r+'/'x', Path.open and os.open."""
        for path in sorted(SRC.glob("*.py")):
            tree = ast.parse(path.read_text(), filename=path.name)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and path.name != "history.py":
                    self._check_call(path.name, node)
                if isinstance(node, ast.Attribute) and node.attr in {"CDLL", "PyDLL", "cdll"}:
                    self.assertEqual(path.name, "procinfo.py", "ctypes loading outside procinfo")
                if isinstance(node, ast.Attribute) and node.attr.startswith("proc_"):
                    # Read-only and without arguments of the process: footprint and program path.
                    self.assertIn(node.attr, {"proc_pid_rusage", "proc_pidpath"}, path.name)

    def _check_call(self, name, node):
        func = node.func
        is_open = (isinstance(func, ast.Name) and func.id == "open") or (
            isinstance(func, ast.Attribute) and func.attr == "open")
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) \
                and func.value.id == "os" and func.attr in {"open", "write", "truncate", "rename",
                                                           "replace", "unlink", "mkdir"}:
            self.fail(f"{name}: os.{func.attr} is not allowed in the package")
        if isinstance(func, ast.Attribute) and func.attr in {"write_text", "write_bytes", "touch",
                                                            "unlink", "mkdir", "rmdir"}:
            self.fail(f"{name}: .{func.attr}() is not allowed in the package")
        if is_open:
            # open(path, mode) vs Path.open(mode)
            pos = node.args[1:2] if isinstance(func, ast.Name) else node.args[0:1]
            modes = list(pos) + [k.value for k in node.keywords if k.arg == "mode"]
            for mode in modes:
                # A non-constant mode cannot be proven read-only: treat it as a failure.
                self.assertIsInstance(mode, ast.Constant, f"{name}: non-constant open() mode")
                self.assertFalse(set(str(mode.value)) & set("wax+"),
                                 f"{name}: open() with write mode {mode.value!r}")

    def test_no_hard_coded_home_or_user(self):
        for name, text in self.sources().items():
            self.assertNotRegex(text, r"/Users/[A-Za-z0-9]", name)
        for path in (ROOT / "tests" / "fixtures" / "research").iterdir():
            self.assertNotRegex(path.read_text(), r"/Users/[A-Za-z0-9]", path.name)

    def test_no_sudo_or_kill_in_any_argv(self):
        for name, text in self.sources().items():
            self.assertNotRegex(text, r"\[\s*['\"](sudo|kill|pkill|killall)['\"]", name)


class AstScanSelfCheck(unittest.TestCase):
    """The AST scan must actually reject what the old regex missed."""

    def test_detects_write_modes_and_os_open(self):
        checker = SourceScan()
        for bad in ("open(p, 'r+')", "open(p, mode='x')", "p.open('wb')", "os.open(p, 0)",
                    "p.write_text('x')", "open(p, m)"):
            node = ast.parse(bad).body[0].value
            with self.subTest(code=bad), self.assertRaises(AssertionError):
                checker._check_call("x.py", node)
        checker._check_call("x.py", ast.parse("open(p, 'rb')").body[0].value)
        checker._check_call("x.py", ast.parse("open(p)").body[0].value)


class Privacy(unittest.TestCase):
    def test_redactor(self):
        r = Redactor("/Users/alice", "alice")
        self.assertEqual(r.text("/Users/alice/Library/x"), "<HOME>/Library/x")
        self.assertEqual(r.text("/Users/bob/Library/x"), "/Users/[REDACTED]/Library/x")
        self.assertEqual(r.text("com.alice.agent"), "com.[REDACTED].agent")
        self.assertEqual(r.text("/Users/Shared/x"), "/Users/Shared/x")
        self.assertEqual(r.tree({"/Users/alice": ["alice"]}), {"<HOME>": ["[REDACTED]"]})

    def test_unknown_requires_null_and_reason(self):
        with self.assertRaises(SchemaError):
            metric(1, "bytes", "gauge", "s", "UNKNOWN", "x")
        with self.assertRaises(SchemaError):
            metric(None, "bytes", "gauge", "s", "UNKNOWN", "")
        with self.assertRaises(SchemaError):
            metric(float("nan"), "bytes", "gauge", "s", "MEASURED")
        with self.assertRaises(SchemaError):
            metric(None, "bytes", "gauge", "s", "MEASURED")

    def test_no_process_arguments_collected(self):
        text = (SRC / "runner.py").read_text()
        self.assertNotRegex(text, r"args=|command=|comm=")


if __name__ == "__main__":
    unittest.main()
