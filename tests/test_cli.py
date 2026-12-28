"""CLI-Specification.md: schema, units, UNKNOWN reasons, exit codes, streams, consumer."""

import json
import os
import tempfile
import unittest

from helpers import (
    BOOT,
    FAKE_HOME,
    FAKE_USER,
    T0,
    FakeClock,
    FakeFS,
    SystemState,
    balanced_counters,
    parse_stdout,
    run_cli,
    spiking_state,
)
from mmo.consumer import admission_permits
from mmo.envelope import ENVELOPE_KEYS, rfc3339, validate_envelope


def write_tmp(obj_or_text):
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w") as fh:
        fh.write(obj_or_text if isinstance(obj_or_text, str) else json.dumps(obj_or_text))
    return path


class Envelope(unittest.TestCase):
    def assert_tolerance_fields(self, layer1):
        for key, expected in (("tolerance", 700), ("tolerance_min", 100), ("tolerance_max", 700)):
            self.assertIs(type(layer1[key]["value"]), int, key)
            self.assertEqual(layer1[key]["value"], expected, key)

    def test_tolerance_is_null_for_build_without_range(self):
        state = SystemState()
        state.build = "99Z999"
        code, out, _, _ = run_cli(["memory", "--json"], state)
        layer1 = parse_stdout(out)["data"]["levels"]["1"]
        self.assertEqual(code, 0)
        for key in ("tolerance", "tolerance_min", "tolerance_max"):
            self.assertIsNone(layer1[key]["value"], key)
            self.assertTrue(layer1[key]["reason"], key)

    def test_memory_json_is_one_valid_object(self):
        code, out, err, runner = run_cli(["memory", "--json"])
        env = parse_stdout(out)
        self.assertEqual(code, 0)
        self.assertEqual(list(env.keys()), list(ENVELOPE_KEYS))
        self.assertEqual(validate_envelope(env), [])
        self.assertEqual(env["exit_code"], code)
        self.assertEqual(env["schema_version"], 1)
        self.assertEqual(env["build"], "25G342")
        self.assertEqual(env["samples"], 1)
        self.assertEqual(env["window_s"], 0)
        self.assertEqual(set(env["data"]["levels"]), {"0", "1", "2", "3", "4", "5"})
        self.assertEqual(env["data"]["levels"]["4"]["swap_used"]["unit"], "bytes")
        diagnostic = env["data"]["levels"]["1"]["layer1_unexplained_pages"]
        counters = balanced_counters()
        expected = env["data"]["levels"]["0"]["usable_pages"]["value"] - sum(
            counters[key]
            for key in (
                "free", "speculative", "active", "inactive", "throttled", "wired",
                "compressor_occupied",
            )
        )
        self.assertEqual(diagnostic["value"], expected)
        self.assertEqual(diagnostic["unit"], "pages")
        self.assertEqual(diagnostic["provenance"], "COMPUTED")
        self.assert_tolerance_fields(env["data"]["levels"]["1"])
        self.assertEqual(err, "")
        self.assertEqual(runner.forbidden_calls(), [])

    def test_text_mode_is_default(self):
        code, out, _, _ = run_cli(["memory"])
        self.assertTrue(out.startswith("mmo memory: ok"))
        self.assertEqual(code, 0)

    def test_unknown_command_exit_2_command_null(self):
        code, out, _, _ = run_cli(["bogus", "--json"])
        env = parse_stdout(out)
        self.assertEqual((code, env["status"], env["command"]), (2, "invalid_request", None))
        self.assertEqual(validate_envelope(env), [])

    def test_missing_command_exit_2(self):
        code, out, _, _ = run_cli(["--json"])
        self.assertEqual(code, 2)
        self.assertEqual(parse_stdout(out)["errors"][0]["code"], "missing_command")

    def test_bad_argument_exit_2(self):
        code, out, _, _ = run_cli(["measure", "--samples", "abc", "--json"])
        self.assertEqual(code, 2)
        code, out, _, _ = run_cli(["explain", "gui/0", "x", "--json"])
        self.assertEqual(code, 2)
        self.assertIn("gui/501", parse_stdout(out)["errors"][0]["message"])

    def test_missing_required_metric_exit_3(self):
        state = SystemState()
        del state.sysctl["kern.memorystatus_vm_pressure_level"]
        code, out, _, _ = run_cli(["memory", "--json"], state)
        env = parse_stdout(out)
        self.assertEqual((code, env["status"]), (3, "partial"))
        lvl = env["data"]["levels"]["3"]["pressure_level"]
        self.assertIsNone(lvl["value"])
        self.assertEqual(lvl["provenance"], "UNKNOWN")
        self.assertTrue(lvl["reason"])

    def test_collection_failure_exit_5(self):
        state = SystemState()
        state.sysctl = {}
        state.vm_ok = False
        code, out, _, _ = run_cli(["memory", "--json"], state)
        self.assertEqual((code, parse_stdout(out)["status"]), (5, "error"))

    def test_sudo_read_refused_exit_4_without_privileged_call(self):
        for cmd in ("processes", "services"):
            code, out, _, runner = run_cli([cmd, "--sudo-read", "--json"])
            self.assertEqual(code, 4)
            self.assertEqual(parse_stdout(out)["status"], "refused")
            self.assertFalse(any(c[0] == "sudo" for c in runner.calls))

    def test_argument_check_precedes_permission(self):
        code, _, _, _ = run_cli(["services", "--domain", "gui/0", "--sudo-read", "--json"])
        self.assertEqual(code, 2)


class Measure(unittest.TestCase):
    def test_full_series_and_footprint_grid(self):
        clock = FakeClock()
        code, out, err, runner = run_cli(["measure", "--json"], clock=clock)
        env = parse_stdout(out)
        self.assertEqual(code, 0)
        self.assertEqual(env["samples"], 61)
        self.assertEqual(env["window_s"], 600)
        self.assertEqual([f["index"] for f in env["data"]["sys_footprint"]], [0, 20, 40, 60])
        for p in env["data"]["series"]:
            self.assertIn("timestamp", p)
            self.assertEqual(p["boot_time"], BOOT)
        self.assertEqual(env["data"]["summary"]["free"]["method"], "R-7")
        self.assertIn("blocking", err)
        self.assertNotIn("{", err)  # stderr holds hints only, no JSON
        self.assertEqual(runner.forbidden_calls(), [])

    def test_short_series_is_partial(self):
        code, out, _, _ = run_cli(["measure", "--samples", "5", "--json"])
        self.assertEqual(code, 3)
        self.assertTrue(any(p["code"] == "incomplete_window"
                            for p in parse_stdout(out)["data"]["window_problems"]))

    def test_out_of_range_points_in_window(self):
        cases = (
            ({10: 1000}, 0, []),
            ({10: 1000, 20: 50}, 0, []),
            ({10: 1000, 20: 50, 30: 1001}, 3, ["layer1_out_of_range"]),
        )
        for residuals, expected_code, problems in cases:
            with self.subTest(points=len(residuals)):
                code, out, _, _ = run_cli(["measure", "--json"], spiking_state(residuals))
                env = parse_stdout(out)
                self.assertEqual((code, env["exit_code"]), (expected_code, expected_code))
                self.assertEqual([p["code"] for p in env["data"]["window_problems"]], problems)
                self.assertNotIn("problems", env["data"])
                codes = [w["code"] for w in env["warnings"]]
                self.assertEqual(codes.count("residual_out_of_range"), len(residuals))
                self.assertEqual(codes.count("layer1_residual_out_of_range"), 1)
                for index, point in enumerate(env["data"]["series"]):
                    layer1 = point["levels"]["1"]
                    self.assertIs(type(layer1["tolerance"]["value"]), int)
                    self.assertEqual(layer1["reconciliation"]["value"],
                                     "OUT_OF_RANGE" if index in residuals else "VALID")


class Admission(unittest.TestCase):
    def measure_output(self, state=None, clock=None):
        clock = clock or FakeClock()
        code, out, _, _ = run_cli(["measure", "--json"], state, clock=clock)
        self.assertEqual(code, 0)
        return out, clock

    def test_fresh_window_allow(self):
        code, out, err, _ = run_cli(["admission", "--json"])
        env = parse_stdout(out)
        self.assertEqual((code, env["data"]["decision"], env["data"]["reason"]),
                         (0, "ALLOW", "STABLE"))
        self.assertEqual(env["data"]["source"], "fresh_window")
        self.assertEqual(len(env["data"]["trends"]["swapouts"]), 60)
        self.assertIn("600 s", err)
        self.assertTrue(admission_permits(out, code))

    def test_growth_defers_via_cli(self):
        state = SystemState()
        state.counters = balanced_counters()

        def bump(s):
            s.counters = dict(s.counters, pageouts=s.counters["pageouts"] + 1)

        state.on_vm_stat = bump
        code, out, _, _ = run_cli(["admission", "--json"], state)
        env = parse_stdout(out)
        self.assertEqual((code, env["data"]["decision"]), (0, "DEFER"))
        self.assertFalse(admission_permits(out, code))

    def test_input_fresh_is_evaluated_without_new_window(self):
        out, clock = self.measure_output()
        path = write_tmp(out)
        try:
            clock.now += 30
            code, res, err, runner = run_cli(["admission", "--input", path, "--json"],
                                             clock=clock)
        finally:
            os.unlink(path)
        env = parse_stdout(res)
        self.assertEqual((code, env["data"]["decision"]), (0, "ALLOW"))
        self.assertEqual(env["data"]["source"], "input")
        self.assertFalse(any(c[0] == "vm_stat" for c in runner.calls))
        self.assertEqual(err, "")

    def test_input_stale_is_invalid_window(self):
        out, clock = self.measure_output()
        path = write_tmp(out)
        try:
            clock.now += 3600
            code, res, _, _ = run_cli(["admission", "--input", path, "--json"], clock=clock)
        finally:
            os.unlink(path)
        env = parse_stdout(res)
        self.assertEqual((code, env["data"]["decision"], env["data"]["reason"]),
                         (3, "UNKNOWN", "INVALID_WINDOW"))
        self.assertFalse(admission_permits(res, code))

    def test_input_from_other_boot_is_invalid_even_if_critical(self):
        state = SystemState()
        state.sysctl["kern.memorystatus_vm_pressure_level"] = "4"
        out, clock = self.measure_output(state)
        path = write_tmp(out)
        new_boot = SystemState()
        new_boot.sysctl["kern.boottime"] = f"{{ sec = {BOOT + 999}, usec = 0 }}"
        try:
            code, res, _, _ = run_cli(["admission", "--input", path, "--json"], new_boot,
                                      clock=clock)
        finally:
            os.unlink(path)
        env = parse_stdout(res)
        self.assertEqual((code, env["data"]["decision"]), (3, "UNKNOWN"))
        self.assertTrue(any(p["code"] == "boot_time_mismatch" for p in env["data"]["problems"]))

    def test_corrupted_input_closes_admission(self):
        path = write_tmp("{not json")
        try:
            code, res, _, _ = run_cli(["admission", "--input", path, "--json"])
        finally:
            os.unlink(path)
        env = parse_stdout(res)
        self.assertEqual((code, env["status"]), (5, "error"))
        self.assertFalse(admission_permits(res, code))

    def test_missing_input_file_is_invalid_request(self):
        code, _, _, _ = run_cli(["admission", "--input", "/nonexistent/x.json", "--json"])
        self.assertEqual(code, 2)


class Consumer(unittest.TestCase):
    def test_consumer_requires_version_1_code_0_allow(self):
        _, out, _, _ = run_cli(["admission", "--json"])
        self.assertTrue(admission_permits(out, 0))
        env = json.loads(out)
        for mutate in (
            lambda e: e.update(schema_version=2),
            lambda e: e.update(exit_code=3, status="partial"),
            lambda e: e["data"].update(decision="DEFER"),
            lambda e: e.update(command="measure"),
            lambda e: e.pop("warnings"),
        ):
            broken = json.loads(json.dumps(env))
            mutate(broken)
            self.assertFalse(admission_permits(json.dumps(broken), 0))
        self.assertFalse(admission_permits(out[: len(out) // 2], 0))
        self.assertFalse(admission_permits("", 0))
        self.assertFalse(admission_permits(out, 3))


class ServicesAndPlan(unittest.TestCase):
    def state_and_fs(self):
        state = SystemState()
        state.print_disabled["gui/501"] = (
            '\n\tdisabled services = {\n\t\t"com.orig.enabled" => enabled\n\t}\n')
        state.print_domain["gui/501"] = (
            "gui/501 = {\n\tservices = {\n\t\t     900      - \tcom.testuser.agent\n\t}\n}\n")
        state.ps = "  900     2048 Fri Dec 18 11:44:27 2026\n"
        exe = f"{FAKE_HOME}/Applications/Agent.app/Contents/MacOS/agent"
        state.codesign[exe] = "Identifier=x\nTeamIdentifier=ABCDE12345\n"
        state.codesign["/opt/orig"] = "Identifier=y\nTeamIdentifier=ZZZZZ99999\n"
        fs = FakeFS({
            f"{FAKE_HOME}/Library/LaunchAgents/com.testuser.agent.plist":
                {"Label": "com.testuser.agent", "ProgramArguments": [exe]},
            "/Library/LaunchAgents/com.orig.enabled.plist":
                {"Label": "com.orig.enabled", "Program": "/opt/orig"},
            "/System/Library/LaunchAgents/com.apple.Dock.plist":
                {"Label": "com.apple.Dock.agent", "Program": "/System/Library/Dock"},
        })
        return state, fs

    def test_services_redacts_user_and_home(self):
        state, fs = self.state_and_fs()
        code, out, err, runner = run_cli(["services", "--json"], state, fs=fs)
        env = parse_stdout(out)
        self.assertEqual(code, 0)
        self.assertNotIn(FAKE_USER, out + err)
        self.assertNotIn(FAKE_HOME, out + err)
        self.assertIn("<HOME>/Library/LaunchAgents", out)
        self.assertFalse(env["data"]["graph_complete"])
        self.assertEqual(runner.forbidden_calls(), [])
        self.assertTrue(any(w["code"] == "btm_unknown" for w in env["warnings"]))

    def test_explain_one_key(self):
        state, fs = self.state_and_fs()
        code, out, _, _ = run_cli(["explain", "gui/501", "com.orig.enabled", "--json"], state,
                                  fs=fs)
        env = parse_stdout(out)
        self.assertEqual(code, 0)
        self.assertEqual(env["data"]["service"]["override"], "EXPLICIT_ENABLED")
        self.assertTrue(env["data"]["evidence"])
        self.assertTrue(env["data"]["limitations"])
        code, out, _, _ = run_cli(["explain", "system", "com.orig.enabled", "--json"], state,
                                  fs=fs)
        self.assertEqual(code, 3)
        self.assertIsNone(parse_stdout(out)["data"]["service"])

    def test_plan_is_dry_run_and_unconfirmed_apply_is_refused(self):
        state, fs = self.state_and_fs()
        code, out, _, runner = run_cli(["plan", "--json"], state, fs=fs)
        env = parse_stdout(out)
        self.assertEqual(code, 0)
        self.assertTrue(env["data"]["dry_run"])
        self.assertEqual(env["data"]["apply_status"], "CONFIRMATION_REQUIRED")
        self.assertEqual([i["label"] for i in env["data"]["items"]], ["com.[REDACTED].agent"])
        reasons = {e["label"]: e["reason"] for e in env["data"]["excluded"]}
        self.assertEqual(reasons["com.orig.enabled"], "ORIGINAL_OVERRIDE")
        self.assertEqual(reasons["com.apple.Dock.agent"], "PROTECTED")
        self.assertFalse(any(e["domain"] == "system" for e in env["data"]["items"]))
        self.assertFalse(any(c[:2] == ["launchctl", "print"] and c[2] == "system"
                             for c in runner.calls))
        self.assertEqual(runner.forbidden_calls(), [])

        code, out, _, runner = run_cli(["plan", "--apply", "--json"], state, fs=fs)
        self.assertEqual((code, parse_stdout(out)["status"]), (4, "refused"))
        self.assertEqual(runner.calls, [])  # refused before any collection

    def test_no_consent_is_cached_between_runs(self):
        for _ in range(2):
            code, _, _, runner = run_cli(["plan", "--apply", "--json"])
            self.assertEqual(code, 4)
            self.assertEqual(runner.calls, [])

    def test_processes_coverage_and_observer(self):
        state = SystemState()
        state.ps = ("    1     1000 Fri Dec 18 11:44:27 2026\n"
                    " 4242     2000 Fri Dec 18 11:44:28 2026\n")
        code, out, _, _ = run_cli(["processes", "--json"], state,
                                  footprint_fn=lambda pid: (777, None) if pid == 4242
                                  else (None, "permission denied"))
        env = parse_stdout(out)
        self.assertEqual(code, 0)
        self.assertEqual(env["data"]["observer_footprint"]["value"], 777)
        self.assertEqual(env["data"]["coverage"]["footprint_available"], 1)
        unknown = [i for i in env["data"]["items"] if i["pid"] == 1][0]["footprint"]
        self.assertEqual(unknown["reason"], "permission denied")
        self.assertTrue(any(w["code"] == "footprint_partial" for w in env["warnings"]))

    def test_profile(self):
        code, out, _, _ = run_cli(["profile", "--json"])
        env = parse_stdout(out)
        self.assertEqual(code, 0)
        self.assertTrue(env["data"]["build_verified"])
        self.assertFalse(env["data"]["capabilities"]["btm"])
        self.assertEqual(env["data"]["page_size"]["value"], 16384)


class Timestamps(unittest.TestCase):
    def test_collected_at_is_utc_rfc3339(self):
        _, out, _, _ = run_cli(["memory", "--json"])
        self.assertEqual(parse_stdout(out)["collected_at"], rfc3339(T0))


if __name__ == "__main__":
    unittest.main()
