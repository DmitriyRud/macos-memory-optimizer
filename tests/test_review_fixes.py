"""Regression tests for MVP-REVIEW.md findings F-02 .. F-09.

Every test works on synthetic or saved data; nothing touches the live system.
"""

import ast
import builtins
import io
import json
import os
import pwd
import re
import subprocess
import sys
import tempfile
import traceback
import unittest
from types import SimpleNamespace
from unittest import mock

from helpers import (
    BUILD,
    FAKE_HOME,
    FAKE_USER,
    FIXTURES,
    ROOT,
    T0,
    FakeClock,
    FakeFS,
    RecordingRunner,
    SystemState,
    make_window,
    parse_stdout,
    run_cli,
)
from mmo import admission
from mmo import cli as cli_module
from mmo.cli import Context, _redacting_excepthook, main
from mmo.consumer import admission_permits
from mmo.envelope import metric_value, parse_rfc3339, rfc3339, validate_envelope
from mmo.parsers import (
    MIB,
    ParseError,
    parse_codesign,
    parse_print_disabled,
    parse_print_domain,
    parse_ps,
    parse_sys_footprint,
    parse_sysctl,
    parse_vm_stat,
)
from mmo.redact import Redactor
from mmo.runner import ABSOLUTE_PATHS, PS_ARGV, PolicyViolation, Result, SubprocessRunner
from mmo.series import quantile_r7
from test_research_fixtures import load_points

SRC = ROOT / "src" / "mmo"


def write_tmp(obj_or_text):
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w") as fh:
        fh.write(obj_or_text if isinstance(obj_or_text, str) else json.dumps(obj_or_text))
    return path


class InterruptingClock(FakeClock):
    """A clock whose sleep is interrupted, as by Ctrl-C in the middle of a blocking window."""

    def sleep(self, seconds):
        raise KeyboardInterrupt


# ---------------------------------------------------------------- F-02


class Interrupt(unittest.TestCase):
    def assert_clean(self, text):
        self.assertNotIn("/Users/", text)
        self.assertNotIn(FAKE_USER, text)
        self.assertNotIn("Traceback", text)

    def test_ctrl_c_during_measure_gives_one_json_error_and_exit_5(self):
        for argv in (["measure", "--json"], ["admission", "--json"]):
            with self.subTest(argv=argv):
                code, out, err, runner = run_cli(argv, clock=InterruptingClock())
                env = parse_stdout(out)
                self.assertEqual(code, 5)
                self.assertEqual((env["status"], env["exit_code"]), ("error", 5))
                self.assertEqual(env["errors"][0]["code"], "interrupted")
                self.assertIsNone(env["data"])
                self.assertEqual(validate_envelope(env), [])
                self.assert_clean(out + err)
                self.assertFalse(admission_permits(out, code))
                self.assertEqual(runner.forbidden_calls(), [])

    def test_ctrl_c_text_mode_has_no_traceback(self):
        code, out, err, _ = run_cli(["measure"], clock=InterruptingClock())
        self.assertEqual(code, 5)
        self.assert_clean(out + err)
        self.assertIn("interrupted", out + err)

    def test_ctrl_c_with_real_redactor_leaks_no_home_or_user(self):
        home = os.path.expanduser("~")
        user = pwd.getpwuid(os.getuid()).pw_name
        out, err = io.StringIO(), io.StringIO()
        clock = InterruptingClock()
        ctx = Context(runner=RecordingRunner(SystemState().handle), clock=clock,
                      sleep=clock.sleep, monotonic=clock.monotonic,
                      redactor=Redactor.from_environment(), uid=501, home=home,
                      fs=FakeFS(), self_pid=4242, stdout=out, stderr=err)
        code = main(["measure", "--json"], ctx)
        text = out.getvalue() + err.getvalue()
        self.assertEqual(code, 5)
        self.assertEqual(len(out.getvalue().splitlines()), 1)
        self.assertNotIn(home, text)
        self.assertNotRegex(text, r"/Users/(?!\[REDACTED\])")
        if len(user) >= 3:
            self.assertNotIn(user, text)

    def test_uncaught_exception_traceback_is_redacted(self):
        home = os.path.expanduser("~")
        user = pwd.getpwuid(os.getuid()).pw_name
        try:
            raise RuntimeError(f"failure at {home}/secret-file")
        except RuntimeError:
            info = sys.exc_info()
        raw = "".join(traceback.format_exception(*info))
        if home not in raw:
            self.skipTest("project is not located under the home directory")
        buf = io.StringIO()
        with mock.patch.object(sys, "stderr", buf):
            _redacting_excepthook(Redactor.from_environment())(*info)
        text = buf.getvalue()
        self.assertIn("RuntimeError", text)
        self.assertNotIn(home, text)
        self.assertNotRegex(text, r"/Users/(?!\[REDACTED\])")
        if len(user) >= 3:
            self.assertNotIn(user, text)

    def test_real_entry_installs_redacting_excepthook(self):
        saved = sys.excepthook
        self.addCleanup(setattr, sys, "excepthook", saved)
        out, err = io.StringIO(), io.StringIO()
        ctx = Context(runner=RecordingRunner(SystemState().handle), stdout=out, stderr=err,
                      redactor=Redactor(FAKE_HOME, FAKE_USER))
        with mock.patch.object(sys, "argv", ["mmo", "bogus", "--json"]):
            self.assertEqual(main(None, ctx), 2)
        self.assertIsNot(sys.excepthook, saved)


class NoOptionAbbreviation(unittest.TestCase):
    def test_f13_abbreviated_options_are_invalid_requests(self):
        for argv in (["plan", "--app", "--json"], ["services", "--sudo", "--json"],
                     ["admission", "--inp", "x", "--json"]):
            with self.subTest(argv=argv):
                code, out, _, runner = run_cli(argv)
                self.assertEqual(code, 2)
                self.assertEqual(parse_stdout(out)["status"], "invalid_request")
                self.assertEqual(runner.calls, [])


# ---------------------------------------------------------------- F-03


class StrictConsumer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        code, out, _, _ = run_cli(["admission", "--json"])
        assert code == 0
        cls.text = out

    def mutated(self, fn):
        env = json.loads(self.text)
        fn(env)
        return json.dumps(env)

    def test_valid_baseline_is_permitted(self):
        self.assertTrue(admission_permits(self.text, 0))

    def test_schema_version_must_be_the_integer_1(self):
        for bad in (True, 1.0, "1", [1], None):
            with self.subTest(schema_version=bad):
                self.assertFalse(admission_permits(
                    self.mutated(lambda e, b=bad: e.update(schema_version=b)), 0))

    def test_exit_code_must_be_the_integer_0(self):
        for bad in (False, 0.0, "0", None):
            with self.subTest(exit_code=bad):
                self.assertFalse(admission_permits(
                    self.mutated(lambda e, b=bad: e.update(exit_code=b)), 0))

    def test_samples_must_be_an_integer(self):
        self.assertFalse(admission_permits(self.mutated(lambda e: e.update(samples=True)), 0))
        self.assertFalse(admission_permits(self.mutated(lambda e: e.update(samples=61.0)), 0))

    def test_process_exit_code_is_required_and_strict(self):
        with self.assertRaises(TypeError):
            admission_permits(self.text)  # type: ignore[call-arg]
        for bad in (None, False, 0.0, "0", 3):
            with self.subTest(process_exit_code=bad):
                self.assertFalse(admission_permits(self.text, bad))

    def test_window_must_be_valid_and_problem_free(self):
        self.assertFalse(admission_permits(
            self.mutated(lambda e: e["data"].update(window_valid=False)), 0))
        self.assertFalse(admission_permits(
            self.mutated(lambda e: e["data"].update(window_valid=1)), 0))
        self.assertFalse(admission_permits(
            self.mutated(lambda e: e["data"].update(problems=[{"code": "x", "detail": "y"}])), 0))
        self.assertFalse(admission_permits(
            self.mutated(lambda e: e["data"].pop("window_valid")), 0))

    def test_non_object_and_garbage_are_closed(self):
        for text in ("[]", "null", "1", "true", '"x"', "{}", "NaN"):
            with self.subTest(text=text):
                self.assertFalse(admission_permits(text, 0))


# ---------------------------------------------------------------- F-04


def window_with_step(index, step, base_frac=0.0):
    """61-point stable window; the interval before point `index` lasts `step` seconds."""
    points = make_window()
    for i, p in enumerate(points):
        offset = i * 10 + base_frac + (step - 10 if i >= index else 0)
        p["timestamp"] = rfc3339(T0 + offset)
    return points


class SubSecondTime(unittest.TestCase):
    def test_rfc3339_keeps_milliseconds_and_round_trips(self):
        self.assertEqual(rfc3339(T0 + 0.25), rfc3339(T0 + 0.25))
        self.assertTrue(rfc3339(T0 + 0.25).endswith(".250Z"))
        for fraction in (0.0, 0.001, 0.25, 0.999):
            self.assertAlmostEqual(parse_rfc3339(rfc3339(T0 + fraction)), T0 + fraction, delta=5e-4)

    def test_parse_accepts_both_forms_and_rejects_the_rest(self):
        self.assertEqual(parse_rfc3339("2026-12-18T12:37:44Z"),
                         parse_rfc3339("2026-12-18T12:37:44.000Z"))
        self.assertAlmostEqual(parse_rfc3339("2026-12-18T12:37:44.5Z")
                               - parse_rfc3339("2026-12-18T12:37:44Z"), 0.5)
        for bad in ("2026-12-18T12:37:44", "2026-12-18T12:37:44+00:00", "2026-12-18 12:37:44Z",
                    "2026-12-18T12:37:44.Z", "x", None, 5):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_rfc3339(bad)

    def test_measured_timestamps_carry_sub_second_part(self):
        code, out, _, _ = run_cli(["measure", "--samples", "3", "--json"],
                                  clock=FakeClock(T0 + 0.5))
        stamps = [p["timestamp"] for p in parse_stdout(out)["data"]["series"]]
        self.assertTrue(all(re.search(r"\.\d{3}Z$", s) for s in stamps), stamps)
        self.assertEqual(code, 3)  # a 3-point series is never a complete window

    def test_step_boundaries_9_and_11_are_valid_and_outside_is_not(self):
        cases = {8.99: False, 9.0: True, 10.0: True, 11.0: True, 11.01: False}
        for step, valid in cases.items():
            with self.subTest(step=step):
                res = admission.evaluate(window_with_step(30, step))
                codes = [p["code"] for p in res.problems]
                if valid:
                    self.assertEqual((res.decision, res.exit_code), ("ALLOW", 0), res.problems)
                else:
                    self.assertIn("step_out_of_range", codes)
                    self.assertEqual((res.decision, res.exit_code), ("UNKNOWN", 3))

    def test_truncation_would_have_hidden_this_step(self):
        # True interval 8.6 s (300.9 -> 309.5). Truncated to whole seconds it reads 9 s and
        # used to be accepted; with sub-second stamps it is rejected.
        points = window_with_step(31, 8.6, base_frac=0.9)
        self.assertEqual(int(parse_rfc3339(points[31]["timestamp"]))
                         - int(parse_rfc3339(points[30]["timestamp"])), 9)
        res = admission.evaluate(points)
        self.assertIn("step_out_of_range", [p["code"] for p in res.problems])
        high = window_with_step(31, 11.4, base_frac=0.9)  # reads 11 s truncated
        self.assertIn("step_out_of_range", [p["code"] for p in admission.evaluate(high).problems])

    def test_window_must_have_exactly_61_points(self):
        for n in (60, 62):
            with self.subTest(n=n):
                res = admission.evaluate(make_window(n))
                self.assertIn("incomplete_window", [p["code"] for p in res.problems])
                self.assertEqual(res.exit_code, 3)
        self.assertEqual(admission.evaluate(make_window(61)).decision, "ALLOW")


# ---------------------------------------------------------------- F-05


FIXED_ENV = {"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}


class SubprocessRunnerContract(unittest.TestCase):
    def run_patched(self, argv, **kwargs):
        fake = SimpleNamespace(returncode=0, stdout="out", stderr="err")
        with mock.patch("mmo.runner.subprocess.run", return_value=fake, **kwargs) as run:
            result = SubprocessRunner().run(argv)
        return run, result

    def test_call_shape_has_no_shell_and_fixed_environment(self):
        run, result = self.run_patched(["sysctl", "hw.pagesize"])
        run.assert_called_once()
        args, kwargs = run.call_args
        cmd = args[0]
        self.assertIsInstance(cmd, list)
        self.assertEqual(cmd, [ABSOLUTE_PATHS["sysctl"], "hw.pagesize"])
        self.assertTrue(cmd[0].startswith("/"))
        self.assertIs(kwargs.get("shell", False), False)
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["env"], FIXED_ENV)
        self.assertIs(kwargs["check"], False)
        self.assertIsNotNone(kwargs["timeout"])
        self.assertEqual(result, Result(0, "out", "err"))

    def test_policy_violation_happens_before_any_process_is_started(self):
        bad = (["sudo", "vm_stat"], ["kill", "1"], ["sh", "-c", "vm_stat"],
               ["vm_stat; rm -rf /"], ["/usr/bin/vm_stat"], ["launchctl", "disable", "gui/501/x"],
               ["launchctl", "print", "gui/501; id"], ["ps", "-axo", "pid=,args="], [])
        for argv in bad:
            with self.subTest(argv=argv), mock.patch("mmo.runner.subprocess.run") as run:
                with self.assertRaises(PolicyViolation):
                    SubprocessRunner().run(argv)
                run.assert_not_called()

    def test_every_allowed_tool_maps_to_an_absolute_path(self):
        self.assertTrue(ABSOLUTE_PATHS)
        for name, path in ABSOLUTE_PATHS.items():
            self.assertTrue(path.startswith("/"), name)
            self.assertNotIn("sudo", path)
        self.assertNotIn("sudo", ABSOLUTE_PATHS)

    def test_failure_modes_map_to_exit_codes_without_raising(self):
        cases = ((FileNotFoundError(), 127), (subprocess.TimeoutExpired("x", 1), 124),
                 (PermissionError(13, "Permission denied"), 126))
        for exc, code in cases:
            with (
                self.subTest(exc=type(exc).__name__),
                mock.patch("mmo.runner.subprocess.run", side_effect=exc),
            ):
                self.assertEqual(SubprocessRunner().run(["vm_stat"]).returncode, code)

    def test_ps_argv_collects_no_process_arguments(self):
        self.assertEqual(PS_ARGV[0], "ps")
        joined = " ".join(PS_ARGV)
        self.assertNotRegex(joined, r"\b(args|command|comm|env)\b")

    def test_no_shell_true_and_no_shell_calls_in_package(self):
        for path in SRC.glob("*.py"):
            tree = ast.parse(path.read_text(), filename=path.name)
            for node in ast.walk(tree):
                if isinstance(node, ast.keyword) and node.arg == "shell":
                    self.fail(f"{path.name}:{node.value.lineno}: 'shell' keyword is forbidden")
            self.assertNotRegex(path.read_text(), r"shell\s*=\s*True|os\.system|os\.popen",
                                path.name)

    def test_runner_is_the_only_module_that_calls_subprocess_run(self):
        callers = []
        for path in SRC.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id == "subprocess"):
                    callers.append((path.name, node.func.attr))
        self.assertEqual(callers, [("runner.py", "run")])


# ---------------------------------------------------------------- F-06


class AppleBinaryBasis(unittest.TestCase):
    def test_apple_path_value_is_marked_as_assumed(self):
        state = SystemState()
        state.print_domain["gui/501"] = (
            "gui/501 = {\n\tservices = {\n\t\t     -      - \tcom.apple.Dock.agent\n"
            "\t\t     -      - \tcom.vendor.agent\n\t}\n}\n")
        fs = FakeFS({
            "/System/Library/LaunchAgents/com.apple.Dock.plist":
                {"Label": "com.apple.Dock.agent", "Program": "/System/Library/Dock"},
            "/Library/LaunchAgents/com.vendor.agent.plist":
                {"Label": "com.vendor.agent", "Program": "/opt/vendor"},
        })
        state.codesign["/opt/vendor"] = "Identifier=v\nTeamIdentifier=ABCDE12345\n"
        _, out, _, runner = run_cli(["services", "--json"], state, fs=fs)
        items = {i["label"]: i for i in parse_stdout(out)["data"]["items"]}
        dock, vendor = items["com.apple.Dock.agent"], items["com.vendor.agent"]
        self.assertTrue(dock["identity"]["apple_platform_binary"])
        self.assertEqual(dock["apple_platform_binary_basis"], "ASSUMED_FROM_PATH")
        self.assertEqual(vendor["apple_platform_binary_basis"], "signature")
        self.assertFalse(
            any(c[0] == "codesign" and c[2].startswith("/System") for c in runner.calls)
        )


# ---------------------------------------------------------------- F-07 (a): saved samples


def parse_plutil_text(text):
    """Minimal parser for `plutil -p` output (test helper; production reads real plists)."""
    lines = [ln.strip() for ln in text.strip().splitlines()]
    pos = 0

    def scalar(token):
        if token in ("true", "false"):
            return token == "true"  # noqa: S105 - plutil boolean token
        if re.fullmatch(r"-?\d+", token):
            return int(token)
        return token.strip('"')

    def block(closer):
        nonlocal pos
        result = {} if closer == "}" else []
        while pos < len(lines):
            line = lines[pos]
            pos += 1
            if line == closer:
                return result
            key, _, rest = line.partition(" => ")
            key = key.strip('"')
            value = block("}" if rest == "{" else "]") if rest in ("{", "[") else scalar(rest)
            if closer == "}":
                result[key] = value
            else:
                result.append(value)
        raise AssertionError("unterminated block")

    assert lines[0] == "{"
    pos = 1
    return block("}")


def split_plutil_samples(text):
    parts = re.split(r"^=== PLUTIL: (.+) ===$", text, flags=re.MULTILINE)
    return {parts[i]: parse_plutil_text(parts[i + 1]) for i in range(1, len(parts), 2)}


class SavedServiceSamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from mmo.services import definition_from_plist
        text = (FIXTURES / "plist_samples_plutil.txt").read_text()
        cls.plists = split_plutil_samples(text)
        cls.defs = {path: definition_from_plist(path, data, None)
                    for path, data in cls.plists.items()}

    def test_four_plists_are_parsed_and_classified_by_source(self):
        self.assertEqual(len(self.plists), 4)
        classes = {os.path.basename(p): d.source_class for p, d in self.defs.items()}
        self.assertEqual(classes["com.apple.Siri.agent.plist"], "SSV")
        self.assertEqual(classes["com.apple.metadata.mds.plist"], "SSV")
        self.assertEqual(classes["com.apple.SafariLaunchAgent.plist"], "CRYPTEX")
        self.assertEqual(classes["com.apple.XProtect.daemon.scan.plist"], "APPLE_LIBRARY")

    def test_label_matches_file_name_and_executable_is_absolute(self):
        for path, defn in self.defs.items():
            with self.subTest(path=path):
                self.assertIsNone(defn.read_error)
                self.assertEqual(defn.label + ".plist", os.path.basename(path))
                self.assertTrue(defn.executable.startswith("/"), defn.executable)

    def test_triggers_are_read_from_plist(self):
        mds = next(d for p, d in self.defs.items() if p.endswith("metadata.mds.plist"))
        self.assertIn("com.apple.metadata.mds", mds.mach_services)
        self.assertEqual(mds.launch_events, ["com.apple.xpc.activity"])
        self.assertIs(mds.keep_alive, True)
        siri = next(d for p, d in self.defs.items() if p.endswith("Siri.agent.plist"))
        self.assertIs(siri.disabled_key, False)
        self.assertEqual(siri.keep_alive, {"SuccessfulExit": False})

    def test_print_service_sample_agrees_with_plist_rules_regardless_of_pid(self):
        from mmo.services import DomainInputs, build_inventory, definition_from_plist
        sample = (FIXTURES / "launchctl_print_service_sample.txt").read_text()
        label = re.search(r"^gui/\d+/(\S+) = \{", sample, re.MULTILINE).group(1)
        path = re.search(r"^\tpath = (\S+)$", sample, re.MULTILINE).group(1)
        program = re.search(r"^\tprogram = (\S+)$", sample, re.MULTILINE).group(1)
        pid = int(re.search(r"^\tpid = (\d+)$", sample, re.MULTILINE).group(1))
        defn = definition_from_plist(path, {"Label": label, "Program": program}, None)
        self.assertEqual((defn.source_class, defn.label, defn.executable),
                         ("SSV", label, program))

        def record(loaded_pid):
            inputs = DomainInputs("gui/501", [defn], {}, True, {label: loaded_pid}, True)
            recs = build_inventory(inputs, build=BUILD, verified_builds=frozenset({BUILD}),
                                   signature_fn=lambda p: None,
                                   footprint_fn=lambda p: (None, "denied"), processes=dict)
            return recs[0]

        running, idle = record(pid), record(None)
        self.assertEqual(running["running"]["state"], "RUNNING")
        self.assertEqual(idle["running"]["state"], "NOT_RUNNING")
        for key in ("protection", "identity", "override", "effective_policy", "loaded"):
            self.assertEqual(running[key], idle[key], key)
        self.assertEqual(running["protection"]["class"], "PROTECTED")

    def test_saved_samples_carry_no_environment_or_private_paths(self):
        for name in ("launchctl_print_service_sample.txt", "plist_samples_plutil.txt"):
            text = (FIXTURES / name).read_text()
            self.assertNotRegex(text, r"/Users/[A-Za-z0-9]", name)
            self.assertNotIn("SSH_AUTH_SOCK", text, name)
            self.assertNotIn("environment = {", text.replace("EnvironmentVariables", ""), name)


# ---------------------------------------------------------------- F-07 (b): unknown formats


class UnknownFormats(unittest.TestCase):
    def test_parsers_do_not_guess(self):
        with self.assertRaises(ParseError):
            parse_vm_stat("totally unexpected output\n")
        with self.assertRaises(ParseError):
            parse_vm_stat("Mach Virtual Memory Statistics: (page size of 16384 bytes)\nnonsense\n")
        self.assertEqual(parse_sysctl("garbage without keys\n!!!"), {})
        self.assertIsNone(parse_sys_footprint("sys_footprint: lots\n"))
        self.assertFalse(parse_print_disabled("not launchctl output").complete)
        self.assertFalse(parse_print_disabled(
            "disabled services = {\n\t\"a\" => maybe\n}\n").complete)
        self.assertFalse(parse_print_domain("???").complete)
        self.assertFalse(parse_print_domain("services = {\n\tgarbage row here now\n}\n").complete)
        self.assertEqual(parse_ps("not a process table\n12 abc\n"), {})
        self.assertIsNotNone(parse_codesign("???", 0).error)
        self.assertIsNotNone(parse_codesign("TeamIdentifier=X", 1).error)

    def test_memory_with_unrecognised_vm_stat_is_partial_not_a_crash(self):
        state = SystemState()
        state.vm_ok = True
        original = state.handle

        def handle(argv):
            if argv[0] == "vm_stat":
                return Result(0, "format of a future macOS\n", "")
            return original(argv)

        runner_state = SimpleNamespace(handle=handle)
        out, err = io.StringIO(), io.StringIO()
        clock = FakeClock()
        ctx = Context(runner=RecordingRunner(runner_state.handle), clock=clock,
                      sleep=clock.sleep, redactor=Redactor(FAKE_HOME, FAKE_USER), uid=501,
                      home=FAKE_HOME, fs=FakeFS(), self_pid=1, stdout=out, stderr=err)
        code = main(["memory", "--json"], ctx)
        env = parse_stdout(out.getvalue())
        self.assertEqual(code, 3)
        layer1 = env["data"]["levels"]["1"]
        self.assertEqual(layer1["free"]["provenance"], "UNKNOWN")
        self.assertTrue(layer1["free"]["reason"])
        self.assertIsNone(layer1["free"]["value"])
        self.assertEqual(validate_envelope(env), [])

    def test_services_with_unrecognised_launchctl_output_is_partial(self):
        state = SystemState()
        state.print_disabled["gui/501"] = "launchctl changed its format\n"
        state.print_domain["gui/501"] = "also changed\n"
        code, out, _, _ = run_cli(["services", "--json"], state)
        env = parse_stdout(out)
        self.assertEqual(code, 3)
        self.assertFalse(env["data"]["graph_complete"])
        self.assertTrue(env["warnings"])


# ---------------------------------------------------------------- F-07 (d, g): leaks


class NoLeaks(unittest.TestCase):
    SECRET = "TOPSECRET-9f3a"  # noqa: S105 - synthetic value used to test redaction

    def assert_clean(self, *texts):
        joined = "".join(texts)
        self.assertNotIn(FAKE_USER, joined)
        self.assertNotIn(FAKE_HOME, joined)
        self.assertNotIn(self.SECRET, joined)

    def state_and_fs(self):
        state = SystemState()
        state.print_domain["gui/501"] = (
            "gui/501 = {\n\tservices = {\n"
            f"\t\t     900      - \tcom.{FAKE_USER}.agent\n\t}}\n}}\n"
        )
        state.ps = ("  900     2048 Fri Dec 18 11:44:27 2026\n"
                    f"  901     4096 Fri Dec 18 11:44:28 2026 {FAKE_HOME}/bin/tool "
                    f"--token={self.SECRET}\n")
        exe = f"{FAKE_HOME}/Applications/Agent.app/Contents/MacOS/agent"
        state.codesign[exe] = (f"Identifier=x\nTeamIdentifier=ABCDE12345\nSecret={self.SECRET}\n"
                               f"Executable={exe} --password={self.SECRET}\n")
        fs = FakeFS({f"{FAKE_HOME}/Library/LaunchAgents/com.{FAKE_USER}.agent.plist":
                     {"Label": f"com.{FAKE_USER}.agent", "ProgramArguments": [exe, self.SECRET]}})
        return state, fs

    def test_every_command_in_json_and_text_mode(self):
        state, fs = self.state_and_fs()
        label = f"com.{FAKE_USER}.agent"
        commands = (["profile"], ["memory"], ["processes"], ["services"],
                    ["explain", "gui/501", label], ["plan"], ["plan", "--keep", label],
                    ["measure", "--samples", "2"], ["admission"])
        for argv in commands:
            for extra in (["--json"], []):
                with self.subTest(argv=argv + extra):
                    _, out, err, _ = run_cli(argv + extra, state, fs=fs)
                    self.assert_clean(out, err)

    def test_error_paths_do_not_echo_private_input(self):
        state, fs = self.state_and_fs()
        for argv in ([f"{FAKE_HOME}/{FAKE_USER}", "--json"],
                     ["explain", "gui/501", f"bad label {FAKE_USER}", "--json"],
                     ["explain", f"{FAKE_HOME}", "x", "--json"],
                     ["plan", "--keep", f"{FAKE_HOME}/x", "--json"],
                     ["plan", "--apply", f"--{FAKE_USER}", "--json"],
                     ["admission", "--input", f"{FAKE_HOME}/{FAKE_USER}.json", "--json"],
                     ["services", "--domain", f"gui/{FAKE_USER}", "--json"],
                     [f"--{FAKE_USER}"]):
            with self.subTest(argv=argv):
                _, out, err, _ = run_cli(argv, state, fs=fs)
                self.assert_clean(out, err)

    def test_internal_error_message_is_redacted(self):
        state = SystemState()
        original = state.handle

        def exploding(argv):
            if argv[0] == "vm_stat":
                raise RuntimeError(f"{FAKE_HOME}/{FAKE_USER} {self.SECRET}")
            return original(argv)

        out, err = io.StringIO(), io.StringIO()
        clock = FakeClock()
        ctx = Context(runner=RecordingRunner(exploding), clock=clock, sleep=clock.sleep,
                      redactor=Redactor(FAKE_HOME, FAKE_USER), uid=501, home=FAKE_HOME,
                      fs=FakeFS(), self_pid=1, stdout=out, stderr=err)
        code = main(["memory", "--json"], ctx)
        self.assertEqual(code, 5)
        self.assertEqual(parse_stdout(out.getvalue())["errors"][0]["code"], "internal_error")
        self.assert_clean(out.getvalue(), err.getvalue())

    def test_process_arguments_never_reach_output(self):
        state, fs = self.state_and_fs()
        code, out, err, runner = run_cli(["processes", "--json"], state, fs=fs)
        self.assertEqual(code, 0)
        self.assert_clean(out, err)
        ps_calls = [c for c in runner.calls if c[0] == "ps"]
        self.assertTrue(ps_calls)
        self.assertTrue(all(tuple(c) == tuple(PS_ARGV) for c in ps_calls), ps_calls)
        env = parse_stdout(out)
        for item in env["data"]["items"]:
            self.assertLessEqual(set(item), {"pid", "start", "footprint", "rss", "self"})

    def test_processes_publishes_no_rss_total(self):
        state = SystemState()
        state.ps = "".join(f"  {pid}  {pid * 10} Fri Dec 18 11:44:27 2026\n"
                           for pid in range(1, 6))
        _, out, _, _ = run_cli(["processes", "--json"], state)
        keys = set()

        def walk(obj):
            if isinstance(obj, dict):
                keys.update(obj)
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)

        walk(parse_stdout(out)["data"])
        self.assertFalse([k for k in keys if re.search(r"total|sum|aggregate|all_", k)], keys)
        # The sum of the five RSS values must not appear as a published number either.
        self.assertNotIn(str(sum(pid * 10 * 1024 for pid in range(1, 6))), out)


# ---------------------------------------------------------------- F-07 (e, f), F-09


class InputBranches(unittest.TestCase):
    def measure_text(self, state=None, args=(), clock=None):
        clock = clock or FakeClock()
        _, out, _, _ = run_cli(["measure", *args, "--json"], state, clock=clock)
        return out, clock

    def admit(self, text, state=None, clock=None, extra=()):
        path = write_tmp(text)
        try:
            code, out, err, runner = run_cli(["admission", "--input", path, *extra, "--json"],
                                             state, clock=clock)
        finally:
            os.unlink(path)
        return code, out, err, runner

    def problems(self, out):
        return [(p["code"], p["detail"]) for p in parse_stdout(out)["data"]["problems"]]

    def test_deny_and_defer_survive_a_partial_window_with_exit_3(self):
        for level, decision, reason in (("4", "DENY", "CRITICAL"), ("2", "DEFER", "WARN")):
            with self.subTest(level=level):
                state = SystemState()
                state.sysctl["kern.memorystatus_vm_pressure_level"] = level
                text, clock = self.measure_text(state, args=("--samples", "5"))
                code, out, _, _ = self.admit(text, state, clock)
                env = parse_stdout(out)
                self.assertEqual(code, 3)
                self.assertEqual((env["data"]["decision"], env["data"]["reason"]),
                                 (decision, reason))
                self.assertIn("incomplete_window", [p[0] for p in self.problems(out)])
                self.assertFalse(admission_permits(out, code))

    def test_build_mismatch_is_unknown(self):
        text, clock = self.measure_text()
        other = SystemState()
        other.build = "25G999"
        code, out, _, _ = self.admit(text, other, clock)
        self.assertEqual(code, 3)
        self.assertIn("build_mismatch", [p[0] for p in self.problems(out)])
        self.assertEqual(parse_stdout(out)["data"]["decision"], "UNKNOWN")

    def test_unknown_build_on_both_sides_does_not_vouch(self):
        text, clock = self.measure_text()
        env = json.loads(text)
        env["build"] = None

        class NoBuild(SystemState):
            def handle(self, argv):
                if argv[0] == "sw_vers":
                    return Result(1, "", "")
                return super().handle(argv)

        code, out, _, _ = self.admit(json.dumps(env), NoBuild(), clock)
        self.assertEqual(code, 3)
        self.assertIn("build_mismatch", [p[0] for p in self.problems(out)])
        self.assertFalse(admission_permits(out, code))

    def test_collected_at_in_the_future_is_rejected(self):
        text, clock = self.measure_text()
        env = json.loads(text)
        env["collected_at"] = rfc3339(clock.now + 4000)
        code, out, _, _ = self.admit(json.dumps(env), None, clock)
        self.assertEqual(code, 3)
        self.assertTrue(any("future" in d for c, d in self.problems(out) if c == "stale_input"))

    def test_max_age_boundary_is_inclusive(self):
        text, clock = self.measure_text()
        clock.now += 300
        code, out, _, _ = self.admit(text, None, clock, ("--max-age", "300"))
        self.assertEqual((code, parse_stdout(out)["data"]["decision"]), (0, "ALLOW"))
        text2, clock2 = self.measure_text()
        clock2.now += 300.5
        code, out, _, _ = self.admit(text2, None, clock2, ("--max-age", "300"))
        self.assertEqual(code, 3)
        self.assertIn("stale_input", [p[0] for p in self.problems(out)])

    def test_max_age_range_is_validated(self):
        for value in ("0", "3601", "-5"):
            with self.subTest(value=value):
                code, _, _, _ = run_cli(["admission", "--max-age", value, "--json"])
                self.assertEqual(code, 2)

    def test_input_too_large_is_an_error(self):
        text, clock = self.measure_text()
        with mock.patch.object(cli_module, "MAX_INPUT_BYTES", 100):
            code, out, _, _ = self.admit(text, None, clock)
        env = parse_stdout(out)
        self.assertEqual(code, 5)
        self.assertEqual(env["errors"][0]["code"], "invalid_input")
        self.assertIn("too large", env["errors"][0]["message"])

    def test_input_must_be_the_output_of_measure(self):
        _, mem, _, _ = run_cli(["memory", "--json"])
        for text, fragment in ((mem, "output of 'mmo measure'"), ("{}", "valid JSON v1 envelope"),
                               ("[1, 2]", "valid JSON v1 envelope"), ("\xff", "UTF-8 JSON")):
            with self.subTest(fragment=fragment):
                code, out, _, _ = self.admit(text)
                env = parse_stdout(out)
                self.assertEqual(code, 5)
                self.assertIn(fragment, env["errors"][0]["message"])
                self.assertFalse(admission_permits(out, code))

    def test_non_object_points_are_rejected(self):
        text, clock = self.measure_text()
        env = json.loads(text)
        env["data"]["series"][3] = 5
        code, out, _, _ = self.admit(json.dumps(env), None, clock)
        self.assertEqual(code, 5)

    def test_f09_old_points_with_a_forged_fresh_collected_at_are_stale(self):
        text, clock = self.measure_text()
        clock.now += 3600
        env = json.loads(text)
        env["collected_at"] = rfc3339(clock.now - 10)  # envelope claims to be fresh
        code, out, _, _ = self.admit(json.dumps(env), None, clock)
        self.assertEqual(code, 3)
        env_out = parse_stdout(out)
        self.assertEqual((env_out["data"]["decision"], env_out["data"]["reason"]),
                         ("UNKNOWN", "INVALID_WINDOW"))
        self.assertTrue(any("last point age" in d for c, d in self.problems(out)))

    def test_f09_points_later_than_collected_at_are_rejected(self):
        text, clock = self.measure_text()
        env = json.loads(text)
        env["collected_at"] = rfc3339(clock.now - 100)
        code, out, _, _ = self.admit(json.dumps(env), None, clock, ("--max-age", "3600"))
        self.assertEqual(code, 3)
        self.assertTrue(any("later than collected_at" in d for _, d in self.problems(out)))

    def test_f09_missing_point_timestamp_is_rejected(self):
        text, clock = self.measure_text()
        env = json.loads(text)
        del env["data"]["series"][10]["timestamp"]
        code, out, _, _ = self.admit(json.dumps(env), None, clock)
        self.assertEqual(code, 3)
        self.assertIn("stale_input", [p[0] for p in self.problems(out)])


# ---------------------------------------------------------------- F-07 (h): quartiles


MIB_PER_PAGE = 16384 / MIB
# Linear (R-7) quartiles of load_normal as recomputed in docs/research/VERIFICATION.md section 1.
VERIFIED_QUARTILES = {
    "free": (864.33, 1898.03, 2326.50, 2742.55, 2784.41),
    "active": (4515.92, 4715.00, 4932.09, 5280.89, 5887.86),
    "inactive": (3900.20, 3960.39, 3960.78, 4030.47, 4540.12),
    "speculative": (1222.16, 1324.89, 1460.78, 1461.97, 1504.48),
    "wired": (1975.59, 2026.08, 2229.56, 2346.73, 2707.22),
    "compressor_occupied": (644.70, 654.84, 654.88, 676.41, 680.11),
}


class VerifiedQuartiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.points = load_points("load_normal_series.txt")

    def test_r7_quartiles_match_verification_md(self):
        self.assertEqual(len(self.points), 73)
        for key, expected in VERIFIED_QUARTILES.items():
            values = [metric_value(p["levels"]["1"][key]) * MIB_PER_PAGE for p in self.points]
            got = (min(values), quantile_r7(values, 0.25), quantile_r7(values, 0.5),
                   quantile_r7(values, 0.75), max(values))
            for g, e in zip(got, expected, strict=True):
                self.assertAlmostEqual(g, e, delta=0.006, msg=key)

    def test_cli_summary_uses_the_same_method(self):
        from mmo.series import summarize
        summary = summarize(self.points)
        free = [metric_value(p["levels"]["1"]["free"]) for p in self.points]
        self.assertEqual(summary["free"]["method"], "R-7")
        self.assertAlmostEqual(summary["free"]["median"], quantile_r7(free, 0.5), places=3)
        self.assertEqual(summary["free"]["n"], 73)


# ---------------------------------------------------------------- F-08: behavioural versions


class BehaviourNotTautology(unittest.TestCase):
    def test_admission_ignores_interface_estimates_rss_and_inactive(self):
        for window_kwargs in ({}, {"levels": [1] * 30 + [2] + [1] * 30}):
            base_points = make_window(**window_kwargs)
            changed = make_window(**window_kwargs)
            for p in changed:
                layer1 = p["levels"]["1"]
                layer1["inactive"]["value"] += 77777
                layer1["active"]["value"] -= 77777
                p["levels"]["5"] = {k: {**v, "value": 1} if isinstance(v, dict) else v
                                    for k, v in p["levels"].get("5", {}).items()}
                p["levels"]["5"]["app_memory"] = 123456789
                p["levels"]["5"]["rss_sum"] = 987654321
            a, b = admission.evaluate(base_points), admission.evaluate(changed)
            self.assertEqual((a.decision, a.reason, a.problems, a.trends),
                             (b.decision, b.reason, b.problems, b.trends))

    def test_no_point_carries_rss(self):
        for p in make_window(3):
            self.assertNotIn("rss", json.dumps(p).lower())

    def test_no_output_makes_a_savings_claim(self):
        state = SystemState()
        state.print_domain["gui/501"] = (
            "gui/501 = {\n\tservices = {\n\t\t     -      - \tcom.vendor.agent\n\t}\n}\n")
        state.codesign["/opt/vendor"] = "Identifier=v\nTeamIdentifier=ABCDE12345\n"
        fs = FakeFS({"/Library/LaunchAgents/com.vendor.agent.plist":
                     {"Label": "com.vendor.agent", "Program": "/opt/vendor"}})
        claim = re.compile(r"\b(saves?|saved|saving|savings|reclaims?|frees? up)\b", re.I)
        key_claim = re.compile(r"sav(e|ing)|reclaim|expected_gain|estimated_(gain|free)", re.I)
        for argv in (["plan"], ["services"], ["explain", "gui/501", "com.vendor.agent"]):
            _, out, _, _ = run_cli(argv + ["--json"], state, fs=fs)
            env = parse_stdout(out)
            self.assertEqual(env["status"], "ok")

            def walk(obj, path="data"):
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        self.assertNotRegex(k, key_claim, f"{path}.{k}")
                        walk(v, f"{path}.{k}")
                elif isinstance(obj, list):
                    for i, v in enumerate(obj):
                        walk(v, f"{path}[{i}]")
                elif isinstance(obj, str) and claim.search(obj):
                    # The only permitted wording denies the claim.
                    self.assertRegex(obj, r"(?i)not established|no .*experiment", path)

            walk(env["data"])
        _, out, _, _ = run_cli(["plan", "--json"], state, fs=fs)
        item = parse_stdout(out)["data"]["items"][0]
        self.assertTrue(any("not established" in t for t in item["limitations"]))

    def test_unconfirmed_apply_is_refused_without_reading_any_consent(self):
        class NoRead:
            def read(self, *a):
                raise AssertionError("stdin must not be read")

            readline = read
            readlines = read

            def isatty(self):
                return True

        real_open = builtins.open
        opened_for_write = []

        def guarded_open(file, mode="r", *a, **k):
            if any(c in mode for c in "wax+"):
                opened_for_write.append(file)
            return real_open(file, mode, *a, **k)

        for _ in range(2):  # a second run must not be influenced by the first
            with mock.patch("builtins.input", side_effect=AssertionError("prompted")), \
                    mock.patch.object(sys, "stdin", NoRead()), \
                    mock.patch("builtins.open", guarded_open):
                code, out, err, runner = run_cli(["plan", "--apply", "--json"])
            self.assertEqual(code, 4)
            self.assertEqual(parse_stdout(out)["errors"][0]["code"], "confirmation_required")
            self.assertEqual(runner.calls, [])
        self.assertEqual(opened_for_write, [])


if __name__ == "__main__":
    unittest.main()
