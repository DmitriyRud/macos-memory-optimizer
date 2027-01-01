"""Optimisation-effect probe: phases, stop conditions and private logs.

The whole outside world is FakeMac: a fake clock, a fake command runner and a fake generation.
No test starts Ollama, reads live processes or waits in real time. The stream tests talk to a
throw-away HTTP server on a free local port.
"""

import contextlib
import http.server
import importlib.util
import io
import json
import re
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import PAGE, ROOT, USABLE_BYTES, VM_LABELS
from mmo.envelope import build_envelope, issue
from mmo.runner import PS_ARGV, PolicyViolation, Result, SubprocessRunner, check_argv

SCRIPT = ROOT / "scripts" / "experiments" / "optimization_effect_probe.py"
_spec = importlib.util.spec_from_file_location("optimization_effect_probe", SCRIPT)
probe = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = probe
_spec.loader.exec_module(probe)

MIB, GIB = 1024 * 1024, 1024 ** 3
SERVE, RUNNER, OBSERVER = 900, 901, 10
LOGIN_PIDS = (50, 51)  # one loginwindow per graphical session
APP_PIDS = {"browser": [101, 102], "ide": [201], "orbstack": [301]}
PS_HEADER = "NAME    ID    SIZE    PROCESSOR    CONTEXT    RUNNER    UNTIL\n"
# Start of each phase for a run without a retry: 180 s, 60 s idle, 120 s, 180 s.
ACTION_T, SETTLE_T, POST_T, PROBE_T = 180, 240, 360, 540


def admit_output(decision="ALLOW", reason="FITS_AND_STABLE", code=0, **changes):
    """What `mmo admit --json` prints; only the fields the probe reads are filled in."""
    data = {"decision": decision, "reason": reason, "model": probe.MODEL}
    env = build_envelope("admit", code, data, collected_at="2026-12-29T10:00:00.000Z",
                         build="25G450", samples=61, window_s=600)
    return Result(code, json.dumps({**env, **changes}), "")


class FakeGeneration:
    def __init__(self, mac, body, timeout):
        self.mac, self.body, self.timeout = mac, body, timeout
        self.started = mac.t
        self.cancelled_at = None
        self.ttft_s, self.final, self.error = None, None, None
        mac.generations.append(self)

    def done(self):
        if self.mac.t - self.started < self.mac.answer_s:
            return False
        self.ttft_s, self.final = 2.0, dict(self.mac.final)
        self.error = self.mac.engine_error
        return True

    def cancel(self):
        self.cancelled_at = self.mac.t


class FakeAdmit:
    """`mmo admit` in flight: answers admit_s seconds after the start, unless cancelled."""

    def __init__(self, mac, argv):
        self.mac, self.result = mac, mac.run(argv)
        self.ends, self.finished, self.cancelled_at = mac.t + mac.admit_s, False, None
        self.cancels = 0
        mac.admits.append(self)

    def wait(self, seconds):
        self.mac.t = min(self.mac.t + seconds, max(self.ends, self.mac.t))
        self.finished = self.mac.t >= self.ends
        return self.result if self.finished else None

    def cancel(self):
        self.cancels += 1
        if not self.finished:
            self.cancelled_at = self.mac.t
        return self.finished or not self.mac.admit_ignores_cancel


class FakeMac:
    def __init__(self, running=("browser", "ide", "orbstack")):
        self.t = 0.0
        self.running = set(running)
        self.calls, self.generations, self.messages = [], [], []
        self.admits = []
        self.admit_ignores_cancel = False
        self.answer_s = 3.0
        self.engine_error = None
        self.final = {"done": True, "load_duration": 1_600_000_000, "eval_count": 32,
                      "prompt_eval_duration": 360_000_000, "prompt_eval_count": 190}
        self.context = 4096
        self.serve = [SERVE]
        self.loaded_before = False
        self.on_announce = lambda: None
        self.extra_processes = lambda t: {}
        self.sessions = lambda t: 1
        self.path = lambda pid: "/Applications/Other.app/Contents/MacOS/Other"
        self.pressure = lambda t: 1
        self.swap_mb = lambda t: 0.0
        self.swapouts = lambda t: 0
        self.compressions = lambda t: 0
        self.decompressions = lambda t: 0
        self.available = lambda t: 8 * GIB
        self.runner_peak = lambda t: 4_779_216_856
        self.runner_footprint = lambda t: 4 * GIB
        # Values in MB, as footprint --sysFootprint prints them; sys_footprint is 9146 MB.
        self.sys_footprint_mb = {"boot_carveout": 1000, "sys_wired": 3000, "sys_unwired": 5146,
                                 "sys_footprint": 9146}
        self.compressor_stored = lambda t: 1000 + int(t * 4)  # pages; changes within a probe
        self.admit, self.admit_s = admit_output(), 0
        self.fail = {}

    @property
    def loaded(self):
        if self.loaded_before:
            return True
        if not self.generations or ("ollama", "stop", probe.MODEL) in self.calls:
            return False
        last = self.generations[-1]
        return self.t - last.started < self.answer_s

    def pids(self):
        apps = [p for app in self.running for p in APP_PIDS[app]]
        return {OBSERVER: 20 * MIB, **dict.fromkeys(apps, 500 * MIB), SERVE: 60 * MIB,
                **dict.fromkeys(LOGIN_PIDS[:self.sessions(self.t)], 30 * MIB),
                **self.extra_processes(self.t),
                **({RUNNER: self.runner_footprint(self.t)} if self.loaded else {})}

    def run(self, argv):
        argv = tuple(argv)
        self.calls.append(argv)
        for prefix, result in self.fail.items():
            if argv[:len(prefix)] == prefix:
                return result
        check_argv(argv)
        return Result(0, "", "") if argv[:2] == ("ollama", "stop") else self._read(argv)

    def _read(self, argv):
        if argv[0] == "pgrep":
            if argv == probe.runners_argv(SERVE):
                pids = [RUNNER] if self.loaded else []
            elif argv == probe.pgrep_argv(probe.SERVE_PATTERN):
                pids = self.serve
            else:
                app = next(a for a, p in probe.APP_PATTERNS.items() if argv[-1] == p)
                pids = APP_PIDS[app] if app in self.running else []
            return Result(0 if pids else 1, "".join(f"{p}\n" for p in pids), "")
        if argv[0] == "mmo":
            return self.admit
        if argv == ("ollama", "ps"):
            row = f"{probe.MODEL}    0a    5.0 GB    100% GPU    {self.context}    mlx    now\n"
            return Result(0, PS_HEADER + (row if self.loaded else ""), "")
        if argv == ("ollama", "--version"):
            return Result(0, "ollama version is 0.40.23\n", "")
        if argv == PS_ARGV:
            return Result(0, "".join(f"{pid} 1024 Tue Dec 29 10:00:00 2026\n"
                                     for pid in self.pids()), "")
        if argv == ("footprint", "--sysFootprint"):
            return Result(0, "".join(f"    {name}:   {mb} MB\n"
                                     for name, mb in self.sys_footprint_mb.items()), "")
        if argv == ("sysctl", "kern.osversion"):
            return Result(0, "kern.osversion: 25G450\n", "")
        if argv[0] == "sysctl":
            return Result(0, f"kern.memorystatus_vm_pressure_level: {self.pressure(self.t)}\n"
                             "kern.memorystatus_level: 70\n"
                             f"vm.swapusage: total = 2048.00M  used = {self.swap_mb(self.t):.2f}M"
                             "  free = 0.00M  (encrypted)\n"
                             f"hw.memsize_usable: {USABLE_BYTES}\n", "")
        if argv == ("vm_stat",):
            values = dict.fromkeys(VM_LABELS, 0)
            values.update(free=self.available(self.t) // PAGE, wired=100_000,
                          swapouts=self.swapouts(self.t),
                          compressor_stored=self.compressor_stored(self.t),
                          compressions=self.compressions(self.t),
                          decompressions=self.decompressions(self.t))
            return Result(0, "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
                          + "".join(f"{VM_LABELS[k]}: {v}.\n" for k, v in values.items()), "")
        raise AssertionError(f"unexpected command: {argv}")

    def sleep(self, seconds):
        self.t += seconds

    def announce(self, text):
        self.messages.append(text)
        self.on_announce()

    def deps(self):
        return probe.Deps(
            runner=self, admit=lambda argv: FakeAdmit(self, argv),
            generate=lambda body, timeout: FakeGeneration(self, body, timeout),
            footprint=lambda pid: self.pids().get(pid),
            peak=lambda pid: self.runner_peak(self.t) if pid == RUNNER else None,
            path=lambda pid: probe.SESSION_PATH if pid in LOGIN_PIDS else self.path(pid),
            monotonic=lambda: self.t, wall=lambda: 1.8e9 + self.t, sleep=self.sleep,
            announce=self.announce)


class RunCase(unittest.TestCase):
    def execute(self, mac, level="L0", action="none", apps=(), probe_type="4096-short"):
        self.log = []
        config = probe.Config(level, action, tuple(apps), probe_type, "4")
        self.assertIsNone(config.problem())
        return probe.Experiment(config, mac.deps(), self.log.append).run()

    def phase_names(self):
        return [r["name"] for r in self.log if r["event"] == "phase"]

    def samples(self, phase):
        return [r for r in self.log if r["event"] == "sample" and r["phase"] == phase]

    def assert_no_probe(self, mac, result, outcome):
        self.assertEqual(result["outcome"], outcome, result["reason"])
        self.assertEqual(mac.generations, [])


class Phases(RunCase):
    def test_control_run_order_and_durations(self):
        mac = FakeMac()
        r = self.execute(mac)
        self.assertEqual((r["outcome"], r["reason"]), ("ok", None))
        self.assertEqual(self.phase_names(), ["pre", "action", "settle", "post", "admit", "probe"])
        starts = [x["t"] - 1.8e9 for x in self.log if x["event"] == "phase"]
        self.assertEqual(starts, [0, ACTION_T, SETTLE_T, POST_T, PROBE_T, PROBE_T])
        self.assertEqual(mac.generations[0].started, PROBE_T)

    def test_windows_are_sampled_at_1_hz_with_four_footprints(self):
        r = self.execute(FakeMac())
        for name in ("pre", "post"):
            times = [s["mono"] for s in self.samples(name)]
            self.assertEqual(len(times), 181)
            self.assertEqual({b - a for a, b in zip(times, times[1:], strict=False)}, {1.0})
            points = r[f"sys_footprint_{name}_samples"]
            self.assertEqual([p["offset_s"] for p in points], [0, 60, 120, 180])
            self.assertEqual({p["bytes"] for p in points}, {9146 * MIB})

    def test_result_fields(self):
        r = self.execute(FakeMac())
        self.assertEqual(r["load_duration_s"], 1.6)
        self.assertEqual(r["ttft_cold_s"], 2.0)
        self.assertEqual(r["prompt_eval_duration_s"], 0.36)
        self.assertEqual(r["eval_count"], 32)
        self.assertEqual(r["peak_bytes"], 4_779_216_856)
        self.assertEqual(r["context_observed"], 4096)
        self.assertEqual(r["engine_version"], "0.40.23")
        self.assertEqual((r["level"], r["closed_apps"], r["max_pressure_level"]), ("L0", [], 1))
        self.assertEqual((r["delta_swap_mb"], r["delta_swapouts"]), (0, 0))
        self.assertIsNone(r["recovery_ratio"])  # nothing was closed
        self.assertTrue(r["advisory"])
        self.assertTrue(r["unload_confirmed"])
        for counter in ("swapins", "pageouts", "compressions"):
            self.assertIn(f"delta_{counter}", r["phases"]["probe"])
        json.dumps(r, allow_nan=False)

    def test_close_is_done_by_the_owner_between_the_windows(self):
        mac = FakeMac()
        mac.on_announce = lambda: mac.running.discard("browser")
        mac.available = lambda t: (6 if "browser" in mac.running else 7) * GIB
        r = self.execute(mac, "L1", "close", ["browser"])
        self.assertEqual(r["outcome"], "ok", r["reason"])
        self.assertEqual(len(mac.messages), 1)
        self.assertEqual(self.phase_names(), ["pre", "action", "settle", "post", "admit", "probe"])
        self.assertEqual(r["closed_apps"], ["browser"])
        self.assertEqual(r["delta_available_bytes"], GIB)
        self.assertEqual(r["closed_apps_footprint_bytes"], 1000 * MIB)
        self.assertAlmostEqual(r["recovery_ratio"], 1.024)

    def test_open_starts_with_the_program_closed(self):
        mac = FakeMac(running=("orbstack",))
        mac.on_announce = lambda: mac.running.add("ide")
        r = self.execute(mac, "L1", "open", ["ide"])
        self.assertEqual(r["outcome"], "ok", r["reason"])
        self.assertIsNone(r["recovery_ratio"])

    def test_action_not_done_in_time(self):
        mac = FakeMac()
        r = self.execute(mac, "L1", "close", ["browser"])
        self.assert_no_probe(mac, r, "env_invalid")
        self.assertEqual(r["reason"], "action_not_completed")
        self.assertEqual(mac.t, ACTION_T + probe.ACTION_TIMEOUT_S)


    def test_action_prompt_is_kept_in_the_result_and_the_log(self):
        mac = FakeMac()
        mac.on_announce = lambda: mac.running.discard("browser")
        r = self.execute(mac, "L1", "close", ["browser"])
        prompt = {"text": mac.messages[0], "wall": 1.8e9 + ACTION_T}
        self.assertIn("browser. Ожидание до 120 с.", prompt["text"])
        self.assertEqual(r["action_prompt"], prompt)
        self.assertEqual([x for x in self.log if x["event"] == "action_prompt_event"],
                         [{"event": "action_prompt_event", "t": prompt["wall"], **prompt}])

    def test_no_action_prompt_without_an_action(self):
        r = self.execute(FakeMac())
        self.assertIsNone(r["action_prompt"])
        self.assertFalse(any(x["event"] == "action_prompt_event" for x in self.log))


class AdmitVerdict(RunCase):
    def verdict(self, output):
        mac = FakeMac()
        mac.admit = output
        r = self.execute(mac)
        # The verdict is a record: neither a refusal nor a failure changes the run.
        self.assertEqual(r["outcome"], "ok", r["reason"])
        return r["admit_decision_pre"]

    def test_every_decision_is_recorded_with_its_reason_in_the_log(self):
        for decision, reason, code in (("ALLOW", "FITS_AND_STABLE", 0), ("DEFER", "GROWTH", 0),
                                       ("DEFER", "WARN", 3), ("DENY", "MODEL_TOO_LARGE", 0),
                                       ("UNKNOWN", "INVALID_WINDOW", 3)):
            with self.subTest(decision=decision, reason=reason):
                self.assertEqual(self.verdict(admit_output(decision, reason, code)), decision)
                event = next(x for x in self.log if x["event"] == "admit")
                self.assertEqual((event["decision"], event["reason"]), (decision, reason))

    def test_failures_give_an_explicit_code(self):
        refused = admit_output(code=2, data=None,
                               errors=[issue("invalid_arguments", "argv", "x")])
        for output, cause in (
            (Result(127, "", "mmo: not found"), "not_found"),
            (Result(126, "", ""), "not_executable"),
            (Result(124, "", "mmo: timed out"), "timeout"),
            (Result(1, "", "Traceback"), "invalid_json_exit_1"),
            (Result(0, "ALLOW", ""), "invalid_json_exit_0"),
            (Result(0, "[]", ""), "invalid_envelope_exit_0"),
            (admit_output(command="admission"), "invalid_envelope_exit_0"),
            (Result(5, admit_output().stdout, ""), "invalid_envelope_exit_5"),
            (refused, "invalid_arguments"),
            (admit_output("allow"), "unexpected_data"),
            (admit_output(data=None), "unexpected_data"),
        ):
            with self.subTest(cause=cause, output=output):
                self.assertEqual(self.verdict(output), f"admit_error:{cause}")

    def test_policy_violation_gives_a_code(self):
        mac = FakeMac()
        with mock.patch.object(probe, "admit_argv", lambda context: ("mmo", "plan")):
            r = self.execute(mac)
        self.assertEqual(r["admit_decision_pre"], "admit_error:policy_violation")

    def test_called_once_before_the_request_with_the_conditions_of_the_probe(self):
        for probe_type, context in (("4096-short", "4096"), ("8192-long", "8192")):
            with self.subTest(probe_type):
                mac = FakeMac()
                mac.context, mac.admit_s = int(context), 600
                r = self.execute(mac, probe_type=probe_type)
                self.assertEqual([c for c in mac.calls if c[0] == "mmo"], [
                    ("mmo", "admit", "qwen3.5:4b", "--context", context, "--batch", "1",
                     "--kv-bits", "16", "--json")])
                self.assertEqual(mac.generations[0].started, PROBE_T + 600)
                self.assertEqual(r["context_tokens"], int(context))

    def test_changes_during_the_window_still_block_the_probe(self):
        mac = FakeMac()
        mac.admit_s = 600
        mac.pressure = lambda t: 2 if t > PROBE_T else 1
        r = self.execute(mac)
        self.assert_no_probe(mac, r, "blocked_pre_warn")
        self.assertEqual(r["admit_decision_pre"], "ALLOW")

        mac = FakeMac()
        original = mac.run

        def run(argv):
            if argv[0] == "mmo":
                mac.running.discard("browser")
            return original(argv)
        mac.run = run
        r = self.execute(mac)
        self.assert_no_probe(mac, r, "env_invalid")
        self.assertEqual(r["reason"], "level_changed_in_admit")

    def test_stays_null_when_the_run_ends_before_it(self):
        mac = FakeMac(running=("ide", "orbstack"))
        self.assertIsNone(self.execute(mac)["admit_decision_pre"])
        self.assertFalse(any(c[0] == "mmo" for c in mac.calls))

    def test_time_limit_covers_a_whole_window(self):
        self.assertGreater(probe.ADMIT_TIMEOUT_S, 600)
        self.assertIs(probe.Deps().admit, probe.AdmitProcess)
        self.assertEqual(probe.Deps().runner._timeout, 5.0)

    def test_saved_json_holds_the_verdict_or_the_code(self):
        for output, expected in ((admit_output("DEFER", "GROWTH"), "DEFER"),
                                 (Result(127, "", ""), "admit_error:not_found")):
            with self.subTest(expected), tempfile.TemporaryDirectory() as tmp:
                mac, out = FakeMac(), Path(tmp).resolve() / "out"
                mac.admit = output
                code = probe.main(["--level", "L0", "--block", "4", "--out-dir", str(out)],
                                  mac.deps())
                self.assertEqual(code, probe.EXIT_OK)
                saved = json.loads(next(out.glob("*.json")).read_text())
                self.assertEqual(saved["admit_decision_pre"], expected)

    def test_allowlist_has_only_the_two_exact_calls(self):
        good = list(probe.admit_argv(4096))
        check_argv(good)
        check_argv(probe.admit_argv(8192))
        for bad in (["mmo"], ["mmo", "admit"], ["mmo", "plan", "--apply", "--yes"],
                    ["mmo", "rollback"], ["mmo", "collect"], [*good, "--policy", "/x"],
                    list(probe.admit_argv(32768)), ["/usr/local/bin/mmo", *good[1:]],
                    [*good[:2], "other", *good[3:]]):
            with self.subTest(bad), self.assertRaises(PolicyViolation):
                check_argv(bad)


class AdmitMonitoring(RunCase):
    """Protocol 6: pressure and swap are polled while `mmo admit` runs."""

    def mac(self, **changes):
        mac = FakeMac()
        mac.admit_s = 600
        for name, value in changes.items():
            setattr(mac, name, value)
        return mac

    def assert_aborted(self, mac, r, cause, outcome, at):
        self.assert_no_probe(mac, r, outcome)
        self.assertEqual(r["admit_decision_pre"], f"admit_aborted:{cause}")
        self.assertEqual(r["reason"], f"{cause}_in_admit")
        self.assertEqual(mac.admits[0].cancelled_at, PROBE_T + at)
        event = next(x for x in self.log if x["event"] == "admit")
        self.assertEqual((event["decision"], event["duration_s"]), (f"admit_aborted:{cause}", at))

    def test_quiet_window_is_polled_every_5_s_and_the_verdict_is_kept(self):
        mac = self.mac()
        r = self.execute(mac)
        self.assertEqual((r["outcome"], r["admit_decision_pre"]), ("ok", "ALLOW"))
        self.assertEqual([s["mono"] - PROBE_T for s in self.samples("admit")],
                         list(range(0, 600, 5)))
        self.assertEqual(r["phases"]["admit"]["max_pressure_level"], 1)
        self.assertIsNone(mac.admits[0].cancelled_at)

    def test_critical_aborts_even_when_it_passes_before_the_end(self):
        mac = self.mac(pressure=lambda t: 4 if PROBE_T + 98 <= t < PROBE_T + 110 else 1)
        r = self.execute(mac)
        self.assert_aborted(mac, r, "critical", "blocked_pre_critical", 100)
        self.assertEqual(r["max_pressure_level"], 4)

    def test_swap_limits_abort_and_values_at_the_limit_do_not(self):
        for name, low, high, cause in (("swap_mb", 128, 129, "swap_growth"),
                                       ("swapouts", 1000, 1001, "swapouts_growth")):
            for value in (low, high):
                with self.subTest(name=name, value=value):
                    def grown(t, value=value):
                        return value if PROBE_T + 50 <= t < PROBE_T + 60 else 0
                    mac = self.mac(**{name: grown})
                    r = self.execute(mac)
                    if value == high:
                        self.assert_aborted(mac, r, cause, "aborted_swap", 50)
                    else:
                        self.assertEqual((r["outcome"], r["admit_decision_pre"]), ("ok", "ALLOW"))

    def test_warn_does_not_abort_the_command(self):
        mac = self.mac(pressure=lambda t: 2 if PROBE_T + 50 <= t < PROBE_T + 60 else 1)
        r = self.execute(mac)
        self.assertEqual(r["admit_decision_pre"], "ALLOW")
        self.assertEqual(r["phases"]["admit"]["max_pressure_level"], 2)

    def failing(self, mac, programs, start=50, end=60):
        """These programs fail in the given seconds of the admit window."""
        original = mac.run

        def run(argv):
            if argv[0] in programs and PROBE_T + start <= mac.t < PROBE_T + end:
                return Result(124, "", "timed out")
            return original(argv)
        mac.run = run
        return mac

    def test_failed_poll_does_not_abort_the_command(self):
        for programs, pressure in ((("sysctl", "vm_stat"), None), (("vm_stat",), 1)):
            with self.subTest(programs):
                mac = self.failing(self.mac(), programs)
                r = self.execute(mac)
                self.assertEqual((r["outcome"], r["admit_decision_pre"]), ("ok", "ALLOW"))
                self.assertIsNone(mac.admits[0].cancelled_at)
                failed = [x for x in self.log if x["event"] == "admit_poll_failed"]
                self.assertEqual([x["pressure"] for x in failed], [pressure, pressure])

    def test_critical_is_seen_while_vm_stat_fails(self):
        mac = self.failing(self.mac(pressure=lambda t: 4 if t >= PROBE_T + 50 else 1),
                           ("vm_stat",))
        r = self.execute(mac)
        self.assert_aborted(mac, r, "critical", "blocked_pre_critical", 50)

    def test_time_limit_cancels_the_command(self):
        mac = self.mac(admit_s=10_000)
        r = self.execute(mac)
        self.assertEqual(r["admit_decision_pre"], "admit_error:timeout")
        self.assertEqual(mac.admits[0].cancelled_at, PROBE_T + probe.ADMIT_TIMEOUT_S)

    def test_interrupt_cancels_the_command(self):
        mac = self.mac()

        def pressure(t):
            if t >= PROBE_T + 50:
                raise KeyboardInterrupt
            return 1
        mac.pressure = pressure
        r = self.execute(mac)
        self.assert_no_probe(mac, r, "env_invalid")
        self.assertEqual(r["reason"], "interrupted_by_user")
        self.assertEqual(mac.admits[0].cancelled_at, PROBE_T + 50)

    def test_command_that_ignores_cancel_is_logged_once_and_left_alone(self):
        def interrupt(t):
            if t >= PROBE_T + 50:
                raise KeyboardInterrupt
            return 1
        still = "admit_aborted:still_running"
        for name, changes, decision, outcome, reason in (
                ("critical", {"pressure": lambda t: 4 if t >= PROBE_T + 50 else 1},
                 still, "blocked_pre_critical", "admit_still_running"),
                ("swap", {"swap_mb": lambda t: 129 if t >= PROBE_T + 50 else 0},
                 still, "aborted_swap", "admit_still_running"),
                ("time limit", {"admit_s": 10_000}, still, "env_invalid",
                 "admit_still_running"),
                ("ctrl-c", {"pressure": interrupt}, None, "env_invalid",
                 "interrupted_by_user")):
            with self.subTest(name):
                mac = self.mac(admit_ignores_cancel=True, **changes)
                r = self.execute(mac)
                self.assert_no_probe(mac, r, outcome)
                self.assertEqual(r["admit_decision_pre"], decision)
                self.assertEqual(r["reason"], reason)
                self.assertEqual(mac.admits[0].cancels, 1)
                logged = [x for x in self.log if x["event"] == "admit_still_running"]
                self.assertEqual([x["waited_s"] for x in logged], [probe.ADMIT_TERMINATE_S])
                self.assertTrue(logged[0]["process_may_be_alive"])

    def test_still_running_after_time_limit_skips_preconditions_and_probe(self):
        mac = self.mac(admit_ignores_cancel=True, admit_s=10_000)
        r = self.execute(mac)
        self.assert_no_probe(mac, r, "env_invalid")
        self.assertEqual(r["admit_decision_pre"], "admit_aborted:still_running")
        self.assertEqual(r["reason"], "admit_still_running")
        self.assertEqual(mac.admits[0].cancels, 1)
        self.assertFalse([s for s in self.samples("probe")])
        stop =next(x for x in self.log if x["event"] == "admit_still_running_stop")
        self.assertEqual(stop["superseded_decision"], "admit_error:timeout")

    def test_command_that_ends_is_not_logged_as_running(self):
        for changes in ({}, {"pressure": lambda t: 4 if t >= PROBE_T + 50 else 1}):
            with self.subTest(changes):
                self.execute(self.mac(**changes))
                self.assertNotIn("admit_still_running", [x["event"] for x in self.log])


class AdmitProcessCase(unittest.TestCase):
    """The real process class with a harmless stand-in: our own interpreter instead of mmo."""

    def start(self, code):
        with (mock.patch.dict(probe.ABSOLUTE_PATHS, mmo=sys.executable),
              mock.patch.object(probe, "check_argv")):
            call = probe.AdmitProcess(("mmo", "-c", code))
        self.addCleanup(call.cancel)
        return call

    def test_output_larger_than_a_pipe_and_exit_code(self):
        call = self.start("import sys; print('x' * 300_000); sys.exit(3)")
        res = call.wait(30)
        self.assertEqual((res.returncode, len(res.stdout)), (3, 300_001))
        self.assertTrue(call.cancel())
        self.assertIs(call.wait(0), res)

    def test_cancel_only_terminates(self):
        ignore = "signal.signal(signal.SIGTERM, signal.SIG_IGN)"
        for prefix, ends, code in (("pass", True, -15), (ignore, False, 7)):
            with self.subTest(code), tempfile.TemporaryDirectory() as tmp:
                ready, leave = Path(tmp) / "ready", Path(tmp) / "leave"
                # The stand-in ends by itself: on request, or after 60 s if the test fails.
                call = self.start(
                    "import pathlib, signal, sys, time\n"
                    f"{prefix}\n"
                    f"pathlib.Path({str(ready)!r}).touch()\n"
                    "end = time.monotonic() + 60\n"
                    f"while not pathlib.Path({str(leave)!r}).exists() and time.monotonic() < end:\n"
                    "    time.sleep(0.02)\n"
                    "sys.exit(7)")
                deadline = time.monotonic() + 30
                while not ready.exists() and time.monotonic() < deadline:
                    self.assertIsNone(call.wait(0.02))
                with mock.patch.object(probe, "ADMIT_TERMINATE_S", 1.0), \
                        mock.patch.object(probe.subprocess.Popen, "kill") as kill:
                    self.assertIs(call.cancel(), ends)
                    kill.assert_not_called()
                leave.touch()
                # Its own exit code: nothing stronger than SIGTERM has reached it.
                self.assertEqual(call.wait(30).returncode, code)

    def test_missing_program_and_forbidden_command(self):
        with mock.patch.dict(probe.ABSOLUTE_PATHS, mmo="/nonexistent/mmo"):
            self.assertEqual(probe.AdmitProcess(probe.admit_argv(4096)).wait(0).returncode, 127)
        with mock.patch.object(probe.subprocess, "Popen") as popen:
            with self.assertRaises(PolicyViolation):
                probe.AdmitProcess(("mmo", "plan", "--apply"))
            popen.assert_not_called()


class ProcessRecords(RunCase):
    def records(self, phase):
        return [r for r in self.log if r["event"] == "processes" and r["phase"] == phase]

    def baseline(self, phase):
        return [r for r in self.log if r["event"] == "process_baseline" and r["phase"] == phase]

    def test_every_sample_has_a_process_record(self):
        self.execute(FakeMac())
        for phase in ("pre", "action", "settle", "post"):
            with self.subTest(phase):
                self.assertEqual([r["mono"] for r in self.records(phase)],
                                 [s["mono"] for s in self.samples(phase)])
                self.assertEqual(len(self.baseline(phase)), 1)

    def test_probe_samples_fast_but_process_records_stay_at_1_hz(self):
        self.execute(FakeMac())
        # The base sample before the request shares its time with the first probe sample.
        samples = sorted({s["mono"] for s in self.samples("probe")})
        records = [r["mono"] for r in self.records("probe")]
        self.assertEqual({b - a for a, b in zip(samples, samples[1:], strict=False)},
                         {probe.PROBE_SAMPLE_PERIOD_S})
        # Records come on a 1 Hz grid, on full samples only; the final sample always has one.
        distinct = sorted(set(records))
        self.assertTrue(set(records) <= set(samples))
        self.assertEqual({b - a for a, b in zip(distinct, distinct[1:], strict=False)},
                         {probe.SAMPLE_PERIOD_S})
        self.assertEqual(records[-1], samples[-1])
        self.assertEqual(len(self.baseline("probe")), 1)

    def test_running_process_has_a_footprint_series(self):
        mac = FakeMac()
        mac.extra_processes = lambda t: {700: (100 + int(t) % 7) * MIB}
        self.assertEqual(self.execute(mac)["outcome"], "ok")
        for phase in ("pre", "post", "probe"):
            series = [(r["mono"], r["footprints"]["700"]) for r in self.records(phase)]
            self.assertEqual(series, [(t, (100 + int(t) % 7) * MIB) for t, _ in series])
            row = next(p for p in self.baseline(phase)[0]["processes"] if p["pid"] == 700)
            self.assertEqual(row["name"], "Other")
            self.assertEqual(row["footprint_bytes"], series[0][1])
        self.assertTrue(all(str(RUNNER) not in r["footprints"] for r in self.records("probe")))

    def test_series_ends_with_the_process_and_skips_newcomers(self):
        mac = FakeMac()
        mac.extra_processes = lambda t: {700: MIB} if t < 50 else {701: MIB}
        self.execute(mac)
        records = self.records("pre")
        self.assertEqual([r["mono"] for r in records if "700" in r["footprints"]],
                         list(range(50)))
        self.assertFalse(any("701" in r["footprints"] for r in records))
        self.assertTrue(all("701" in r["footprints"] for r in self.records("post")))

    def test_reused_pid_does_not_continue_the_series(self):
        mac = FakeMac()
        original = mac.run

        def run(argv):
            res = original(argv)
            if tuple(argv) == PS_ARGV and mac.t >= 50:
                old = f"{OBSERVER} 1024 Tue Dec 29 10:00:00"
                self.assertIn(old, res.stdout)
                return Result(0, res.stdout.replace(old, old.replace("10:00", "11:00")), "")
            return res
        mac.run = run
        self.execute(mac)
        self.assertEqual([r["mono"] for r in self.records("pre")
                          if str(OBSERVER) in r["footprints"]], list(range(50)))

    def test_unreadable_footprint_is_only_in_the_baseline(self):
        mac = FakeMac()
        mac.extra_processes = lambda t: {700: None, 702: MIB if t < 50 else None}
        self.execute(mac)
        rows = {p["pid"]: p["footprint_bytes"] for p in self.baseline("pre")[0]["processes"]}
        self.assertIsNone(rows[700])
        records = self.records("pre")
        self.assertFalse(any("700" in r["footprints"] for r in records))
        self.assertEqual([r["footprints"]["702"] for r in records], [MIB] * 50 + [None] * 131)

    def test_sessions_are_counted_in_every_sample(self):
        mac = FakeMac()
        mac.sessions = lambda t: 2 if t >= POST_T + 90 else 1
        r = self.execute(mac)
        self.assertEqual([x["active_user_sessions"] for x in self.records("post")],
                         [1] * 90 + [2] * 91)
        self.assertEqual(r["active_user_sessions"], 2)
        for phase, expected in (("pre", (1, 1)), ("post", (1, 2)), ("probe", (2, 2))):
            summary = r["phases"][phase]
            self.assertEqual((summary["active_user_sessions_min"],
                              summary["active_user_sessions_max"]), expected)

    def test_unrecognised_sessions_stay_null(self):
        mac = FakeMac()
        mac.sessions = lambda t: 0
        r = self.execute(mac)
        self.assertEqual((r["outcome"], r["active_user_sessions"]), ("ok", None))
        self.assertIsNone(r["phases"]["pre"]["active_user_sessions_max"])

    def test_failed_record_is_null_and_does_not_end_the_run(self):
        mac = FakeMac()
        original = mac.run
        # 245 s is in the settling phase, which has no process check of its own.
        mac.run = lambda argv: Result(124, "", "") if tuple(argv) == PS_ARGV and mac.t == 245 \
            else original(argv)
        self.assertEqual(self.execute(mac)["outcome"], "ok")
        failed = [r for r in self.records("settle") if r["footprints"] is None]
        self.assertEqual([(r["mono"], r["active_user_sessions"]) for r in failed], [(245, None)])


class FootprintTail(RunCase):
    def test_last_seconds_of_both_windows_are_read_at_1_hz(self):
        mac = FakeMac()
        reads, original = [], mac.run

        def run(argv):
            # The probe reads sys_footprint too; only reads before its request count here.
            if argv[0] == "footprint" and not mac.generations:
                reads.append(mac.t)
            return original(argv)
        mac.run = run
        r = self.execute(mac)
        tail = list(range(150, 181))
        for name in ("pre", "post"):
            points = r[f"sys_footprint_{name}_tail_samples"]
            self.assertEqual([p["offset_s"] for p in points], tail)
            self.assertEqual({p["bytes"] for p in points}, {9146 * MIB})
        # The last required point and the last tail point are one read.
        self.assertEqual(reads, [start + t for start in (0, POST_T) for t in (0, 60, 120, *tail)])

    def test_tail_does_not_replace_a_required_point(self):
        for moment, outcome in ((120, "env_invalid"), (180, "env_invalid"), (160, "ok")):
            with self.subTest(moment=moment):
                mac = FakeMac()
                original = mac.run
                mac.run = lambda argv, mac=mac, original=original, moment=moment: \
                    Result(1, "", "") if argv[0] == "footprint" and mac.t == moment \
                    else original(argv)
                r = self.execute(mac)
                self.assertEqual(r["outcome"], outcome)
                if outcome == "ok":
                    self.assertEqual(len(r["sys_footprint_pre_tail_samples"]), 30)
                else:
                    self.assertEqual(r["reason"], "sys_footprint_sparse_in_pre")


class LevelMismatch(RunCase):
    def test_refuses_before_any_measurement(self):
        for level, action, apps, running in (
            ("L0", "none", (), ("ide", "orbstack")),
            ("L1", "none", (), ("browser", "ide", "orbstack")),
            ("L2", "none", (), ("ide", "orbstack")),
            ("L3", "none", (), ("orbstack",)),
            ("L1", "close", ("browser",), ("ide", "orbstack")),
            ("L1", "open", ("ide",), ("ide", "orbstack")),
        ):
            with self.subTest(level=level, action=action):
                mac = FakeMac(running)
                r = self.execute(mac, level, action, apps)
                self.assert_no_probe(mac, r, "env_invalid")
                self.assertEqual(r["reason"], "level_mismatch")
                self.assertEqual({c[0] for c in mac.calls}, {"pgrep"})
                self.assertEqual(mac.t, 0)

    def test_failed_pgrep_is_not_read_as_closed(self):
        mac = FakeMac(running=())
        mac.fail[("pgrep",)] = Result(3, "", "internal error")
        r = self.execute(mac, "L3")
        self.assertEqual((r["outcome"], r["reason"]), ("env_invalid", "pgrep_failed"))

    def test_program_reopened_during_the_run(self):
        mac = FakeMac(running=("ide", "orbstack"))
        mac.extra_processes = lambda t: mac.running.add("browser") or {} if t > 400 else {}
        r = self.execute(mac, "L1")
        self.assert_no_probe(mac, r, "env_invalid")
        self.assertEqual(r["reason"], "level_changed_in_post")

    def test_server_not_running_is_never_started(self):
        mac = FakeMac()
        mac.serve = []
        r = self.execute(mac)
        self.assertEqual(r["reason"], "ollama_serve_not_running")
        self.assertNotIn("ollama", {c[0] for c in mac.calls})

    def test_model_already_loaded(self):
        mac = FakeMac()
        mac.loaded_before = True
        r = self.execute(mac)
        self.assert_no_probe(mac, r, "env_invalid")
        self.assertEqual(r["reason"], "model_already_loaded")


class Stationarity(RunCase):
    def test_one_retry_then_success(self):
        mac = FakeMac()
        mac.available = lambda t: (6 if t < 100 else 8) * GIB
        r = self.execute(mac)
        self.assertEqual(r["outcome"], "ok", r["reason"])
        self.assertEqual(self.phase_names()[:4], ["pre", "stationarity_wait", "pre", "action"])
        self.assertIn("available_median_shift", r["stationarity"][0]["problems"])
        self.assertEqual(r["stationarity"][1]["problems"], [])

    def test_second_failure_ends_the_run(self):
        for name, change in (
            ("swapouts", {"swapouts": lambda t: int(t)}),
            ("swap", {"swap_mb": lambda t: t}),
            ("available_iqr", {"available": lambda t: (6 + int(t) % 2) * GIB}),
            ("process_set", {"extra_processes": lambda t: {
                5000 + int(t // 100): 260 * MIB}}),
        ):
            with self.subTest(name):
                mac = FakeMac()
                vars(mac).update(change)
                r = self.execute(mac)
                self.assert_no_probe(mac, r, "env_invalid")
                self.assertEqual(r["reason"], "not_stationary")
                self.assertEqual(self.phase_names(), ["pre", "stationarity_wait", "pre"])
                self.assertIn(name, r["stationarity"][1]["problems"])


    def test_drift_over_the_protocol_limit_refuses_the_probe(self):
        self.assertEqual(probe.STATIONARY_MEDIAN_SHIFT, 256 * MIB)  # protocol 5.3 item 2
        for shift, refused in ((256, False), (257, True)):
            with self.subTest(shift=shift):
                mac = FakeMac()
                # The first window starts at 0, the second at 360 s; both drift half-way.
                mac.available = lambda t, s=shift: 8 * GIB - (s * MIB if t % 360 >= 90 else 0)
                r = self.execute(mac)
                if not refused:
                    self.assertEqual((r["outcome"], r["interrupt_reason"], r["refusal_code"]),
                                     ("ok", None, None))
                    continue
                self.assert_no_probe(mac, r, "env_invalid")
                self.assertEqual(r["stationarity"][1]["problems"], ["available_median_shift"])
                self.assertEqual((r["evidence_class"], r["interrupt_reason"], r["refusal_code"]),
                                 ("interrupted", "non_stationary", "non_stationary_before"))

    def test_pre_attempts_keeps_single_attempt(self):
        r = self.execute(FakeMac())
        self.assertEqual(r["outcome"], "ok")
        self.assertEqual(len(r["pre_attempts"]), 1)
        self.assertEqual(r["pre_attempts"][0]["attempt"], 1)
        summary = {k: v for k, v in r["pre_attempts"][0].items() if k != "attempt"}
        self.assertEqual(summary, r["phases"]["pre"])

    def test_pre_attempts_preserves_first_attempt_processes_after_retry(self):
        mac = FakeMac()
        mac.path = lambda pid: "/opt/homebrew/bin/node" if pid == 5001 else \
            "/Applications/Other.app/Contents/MacOS/Other"
        mac.extra_processes = lambda t: {5001: 260 * MIB} if 50 <= t <= 150 else {}
        r = self.execute(mac)
        self.assertEqual(r["outcome"], "ok", r["reason"])
        self.assertEqual([a["attempt"] for a in r["pre_attempts"]], [1, 2])
        self.assertEqual(r["pre_attempts"][0]["processes_appeared"],
                         [{"pid": 5001, "footprint_bytes": 260 * MIB, "name": "node"}])
        self.assertEqual(r["pre_attempts"][1]["processes_appeared"], [])
        self.assertEqual(r["phases"]["pre"]["processes_appeared"], [])

    def test_pre_attempts_preserves_both_attempts_on_refusal(self):
        mac = FakeMac()
        mac.path = lambda pid: "/opt/homebrew/bin/node" if pid in (5001, 5002) else \
            "/Applications/Other.app/Contents/MacOS/Other"
        mac.extra_processes = lambda t: (
            {5001: 260 * MIB} if 50 <= t <= 150 else
            {5002: 270 * MIB} if 400 <= t <= 500 else {}
        )
        r = self.execute(mac)
        self.assert_no_probe(mac, r, "env_invalid")
        self.assertEqual(r["refusal_code"], "non_stationary_before")
        self.assertEqual([a["attempt"] for a in r["pre_attempts"]], [1, 2])
        self.assertEqual(r["pre_attempts"][0]["processes_appeared"],
                         [{"pid": 5001, "footprint_bytes": 260 * MIB, "name": "node"}])
        self.assertEqual(r["pre_attempts"][1]["processes_appeared"],
                         [{"pid": 5002, "footprint_bytes": 270 * MIB, "name": "node"}])

    def test_non_stationary_before_uses_last_pre_metrics_not_wait(self):
        cases = (
            ("wait_higher_than_second_pre",
             lambda t: 2 if 200 <= t < 350 else 1,
             lambda t: 0.0 if t < 200 else (40.0 if t < 400 else 45.0),
             lambda t: 0 if t < 200 else (50 if t < 400 else 57),
             (1, 5.0, 7), (2, 40.0, 50)),
            ("second_pre_higher_than_wait",
             lambda t: 2 if 400 <= t < 500 else 1,
             lambda t: 0.0 if t < 200 else (2.0 if t < 400 else 14.0),
             lambda t: 0 if t < 200 else (1 if t < 400 else 10),
             (2, 12.0, 9), (1, 2.0, 1)),
        )
        for name, pressure, swap_mb, swapouts, expected_pre, expected_wait in cases:
            with self.subTest(name):
                mac = FakeMac()
                mac.available = lambda t: 8 * GIB - (300 * MIB if t % 360 >= 90 else 0)
                mac.pressure = pressure
                mac.swap_mb = swap_mb
                mac.swapouts = swapouts
                r = self.execute(mac)
                self.assert_no_probe(mac, r, "env_invalid")
                self.assertEqual(r["refusal_code"], "non_stationary_before")
                wait = r["phases"]["stationarity_wait"]
                last_pre = r["phases"]["pre"]
                self.assertEqual(
                    (wait["max_pressure_level"], wait["delta_swap_mb"], wait["delta_swapouts"]),
                    expected_wait)
                self.assertEqual(
                    (last_pre["max_pressure_level"], last_pre["delta_swap_mb"],
                     last_pre["delta_swapouts"]),
                    expected_pre)
                self.assertEqual(
                    (r["max_pressure_level"], r["delta_swap_mb"], r["delta_swapouts"]),
                    expected_pre)
                self.assertEqual(
                    (r["pre_attempts"][1]["max_pressure_level"],
                     r["pre_attempts"][1]["delta_swap_mb"],
                     r["pre_attempts"][1]["delta_swapouts"]),
                    expected_pre)


class SamplingGap(RunCase):
    """The limit is 1 s in every phase, the loading of the model included."""

    def run_with_gap(self, moment, gap, clock="both"):
        """The first sleep at or after the moment makes the interval between two reads = gap."""
        mac = FakeMac()
        mac.answer_s = 10
        original, jumped, wall_only = mac.sleep, [], [0.0]

        def sleep(seconds):
            if mac.t >= moment and not jumped:
                jumped.append(1)
                if clock == "wall":
                    wall_only[0] = gap - seconds
                else:
                    seconds = gap
            original(seconds)
        mac.sleep = sleep
        deps = mac.deps()
        deps.wall = lambda: 1.8e9 + mac.t + wall_only[0]
        mac.deps = lambda: deps
        return mac, self.execute(mac)

    def test_gap_of_1_5_s_interrupts(self):
        self.assertEqual(probe.MAX_GAP_S, 1.0)
        for moment, phase in ((50, "pre"), (200, "action"), (300, "settle"), (400, "post"),
                              (PROBE_T, "probe"), (PROBE_T + 5, "probe")):
            for clock in ("both", "wall"):
                with self.subTest(phase=phase, moment=moment, clock=clock):
                    mac, r = self.run_with_gap(moment, 1.5, clock)
                    self.assertEqual((r["outcome"], r["reason"]),
                                     ("env_invalid", f"sampling_gap_in_{phase}"))
                    self.assertEqual((r["evidence_class"], r["interrupt_reason"]),
                                     ("interrupted", "sampling_gap"))
                    self.assertEqual(r["phases"][phase]["max_gap_s"], 1.5)
                    self.assertEqual(len(mac.generations), int(phase == "probe"))

    def test_gap_of_exactly_1_s_is_accepted(self):
        for moment in (400, PROBE_T):
            _, r = self.run_with_gap(moment, 1.0)
            self.assertEqual((r["outcome"], r["interrupt_reason"]), ("ok", None))

    def test_pressure_is_polled_between_the_samples(self):
        mac = FakeMac()
        mac.pressure = lambda t: 2 if t == POST_T + 10.5 else 1
        r = self.execute(mac)
        self.assert_no_probe(mac, r, "blocked_pre_warn")
        self.assertEqual(r["phases"]["post"]["max_gap_s"], 0.5)

    def test_slow_ollama_ps_does_not_create_sampling_gap(self):
        mac = FakeMac()
        mac.answer_s = 5.0
        ps_started = threading.Event()
        ps_release = threading.Event()
        ps_done = threading.Event()
        orig_run = mac.run
        orig_sleep = mac.sleep

        def run(argv):
            if tuple(argv) == ("ollama", "ps") and mac.generations and not ps_started.is_set():
                ps_started.set()
                ps_release.wait(2.0)
                try:
                    return orig_run(argv)
                finally:
                    ps_done.set()
            return orig_run(argv)

        def sleep(seconds):
            orig_sleep(seconds)
            if ps_started.is_set() and not ps_release.is_set() and mac.t >= PROBE_T + 3.0:
                ps_release.set()
                ps_done.wait(2.0)

        mac.run = run
        mac.sleep = sleep
        r = self.execute(mac)
        self.assertTrue(ps_started.is_set())
        self.assertTrue(ps_done.is_set())
        self.assertEqual((r["outcome"], r["reason"]), ("ok", None))
        self.assertEqual(r["context_observed"], 4096)
        self.assertLessEqual(r["phases"]["probe"]["max_gap_s"], probe.MAX_GAP_S)


class StopBeforeProbe(RunCase):
    def test_warn_in_post_window_blocks_the_probe_but_keeps_the_effect(self):
        mac = FakeMac()
        mac.pressure = lambda t: 2 if POST_T <= t < POST_T + 5 else 1
        r = self.execute(mac)
        self.assert_no_probe(mac, r, "blocked_pre_warn")
        self.assertEqual(r["max_pressure_level"], 2)
        self.assertIsNotNone(r["delta_available_bytes"])
        self.assertEqual(len(r["sys_footprint_post_samples"]), 4)

    def test_warn_only_right_before_the_probe(self):
        mac = FakeMac()
        # The post window ends at 540 s; its last sample is the one before the pre-probe sample.
        seen = []
        mac.pressure = lambda t: 2 if t == PROBE_T and (seen.append(t) or len(seen) > 1) else 1
        self.assert_no_probe(mac, self.execute(mac), "blocked_pre_warn")

    def test_initial_warn_cleared_by_the_action_does_not_block(self):
        mac = FakeMac()
        mac.pressure = lambda t: 2 if t < SETTLE_T else 1
        r = self.execute(mac)
        self.assertEqual(r["outcome"], "ok", r["reason"])
        self.assertEqual(r["phases"]["pre"]["max_pressure_level"], 2)

    def test_critical_stops_at_once_in_every_phase(self):
        for moment in (50, 200, 300, 400):
            with self.subTest(moment=moment):
                mac = FakeMac()
                mac.pressure = lambda t, m=moment: 4 if t >= m else 1
                self.assert_no_probe(mac, self.execute(mac), "blocked_pre_critical")
                self.assertEqual(mac.t, moment)

    def test_swap_limits_after_the_pre_window(self):
        for change, stops in (
            ({"swap_mb": lambda t: 129 if t > 300 else 0}, True),
            ({"swap_mb": lambda t: 128 if t > 300 else 0}, False),
            ({"swapouts": lambda t: 1001 if t > 300 else 0}, True),
            ({"swapouts": lambda t: 1000 if t > 300 else 0}, False),
        ):
            mac = FakeMac()
            vars(mac).update(change)
            r = self.execute(mac)
            self.assertEqual(r["outcome"], "aborted_swap" if stops else "ok")
            self.assertEqual(len(mac.generations), 0 if stops else 1)

    def test_low_memory(self):
        mac = FakeMac()
        mac.available = lambda t: GIB
        self.assert_no_probe(mac, self.execute(mac), "blocked_low_memory")

    def test_foreign_process_over_300_mib(self):
        for size, outcome in ((301, "env_invalid"), (299, "ok")):
            mac = FakeMac()
            mac.extra_processes = lambda t, s=size: {777: s * MIB} if t > 400 else {}
            r = self.execute(mac)
            self.assertEqual(r["outcome"], outcome)
            self.assertEqual(len(r["phases"]["post"]["processes_appeared"]), int(size > 300))

    def test_gap_in_sampling(self):
        mac = FakeMac()
        original, jumped = mac.sleep, []

        def sleep(seconds):
            if mac.t > 400 and not jumped:
                jumped.append(1)
                seconds += 12
            original(seconds)
        mac.sleep = sleep
        r = self.execute(mac)
        self.assert_no_probe(mac, r, "env_invalid")
        self.assertEqual(r["reason"], "sampling_gap_in_post")

    def test_unreadable_metrics_and_missing_footprint(self):
        for prefix, reason in ((("vm_stat",), "memory_metrics_unavailable"),
                               (("footprint",), "sys_footprint_sparse_in_pre")):
            mac = FakeMac()
            mac.fail[prefix] = Result(1, "", "")
            r = self.execute(mac)
            self.assert_no_probe(mac, r, "env_invalid")
            self.assertEqual(r["reason"], reason)


class StopInProbe(RunCase):
    def assert_aborted(self, mac, result, outcome):
        self.assertEqual(result["outcome"], outcome, result["reason"])
        self.assertEqual(result["evidence_class"], "interrupted")
        self.assertIsNotNone(mac.generations[0].cancelled_at)
        self.assertIn(("ollama", "stop", probe.MODEL), mac.calls)
        self.assertTrue(result["unload_confirmed"])

    def test_limits_cancel_the_request_and_unload(self):
        later = PROBE_T + 1
        for change, outcome in (
            ({"pressure": lambda t: 2 if t > later else 1}, "aborted_warn"),
            ({"pressure": lambda t: 4 if t > later else 1}, "aborted_critical"),
            ({"swap_mb": lambda t: 129 if t > later else 0}, "aborted_swap"),
            ({"swapouts": lambda t: 1001 if t > later else 0}, "aborted_swap"),
        ):
            mac = FakeMac()
            mac.answer_s = 30
            vars(mac).update(change)
            r = self.execute(mac)
            self.assert_aborted(mac, r, outcome)
            self.assertLessEqual(mac.generations[0].cancelled_at, later + 1)
            self.assertEqual(r["peak_bytes"], 4_779_216_856)

    def test_small_swap_growth_completes_but_is_not_ok(self):
        mac = FakeMac()
        mac.swapouts = lambda t: 1 if t > PROBE_T + 1 else 0
        r = self.execute(mac)
        self.assertEqual((r["outcome"], r["evidence_class"]), ("aborted_swap", "interrupted"))
        self.assertIsNone(mac.generations[0].cancelled_at)
        self.assertEqual((r["delta_swapouts"], r["eval_count"]), (1, 32))

    def test_timeout_is_90_s_for_4096_and_180_s_for_8192(self):
        for probe_type, limit in (("4096-short", 90), ("8192-long", 180)):
            mac = FakeMac()
            mac.answer_s = 10_000
            mac.context = probe.PROBES[probe_type].context
            r = self.execute(mac, probe_type=probe_type)
            self.assert_aborted(mac, r, "model_failure")
            self.assertEqual(r["reason"], "probe_timeout")
            self.assertEqual(mac.generations[0].timeout, limit)
            self.assertAlmostEqual(mac.generations[0].cancelled_at - PROBE_T, limit, delta=0.5)

    def test_answer_just_before_the_timeout_is_accepted(self):
        mac = FakeMac()
        mac.answer_s = 89
        self.assertEqual(self.execute(mac)["outcome"], "ok")

    def test_wrong_context(self):
        mac = FakeMac()
        mac.context = 8192
        r = self.execute(mac)
        self.assert_aborted(mac, r, "env_invalid")
        self.assertEqual(r["reason"], "context_mismatch")

    def test_engine_error(self):
        mac = FakeMac()
        mac.engine_error = "http_500"
        r = self.execute(mac)
        self.assertEqual((r["outcome"], r["reason"]), ("model_failure", "http_500"))

    def test_missing_eval_count_stays_null(self):
        mac = FakeMac()
        del mac.final["eval_count"]
        r = self.execute(mac)
        self.assertEqual((r["outcome"], r["eval_count"]), ("ok", None))

    def test_interrupt_and_lost_metrics_still_unload(self):
        for kind in ("interrupt", "metrics"):
            mac = FakeMac()
            mac.answer_s = 30

            def pressure(t, mac=mac, kind=kind):
                if t > PROBE_T + 1:
                    if kind == "interrupt" and mac.generations[0].cancelled_at is None:
                        raise KeyboardInterrupt
                    return "x" if kind == "metrics" else 1
                return 1
            mac.pressure = pressure
            self.assert_aborted(mac, self.execute(mac), "env_invalid")

    def test_requests_are_unique_cold_and_carry_the_context(self):
        bodies = []
        for _ in range(2):
            mac = FakeMac()
            self.execute(mac)
            bodies.append(mac.generations[0].body)
        self.assertNotEqual(bodies[0]["prompt"], bodies[1]["prompt"])
        self.assertEqual((bodies[0]["keep_alive"], bodies[0]["options"]["num_ctx"]), (0, 4096))


class PeakAndCompressorTelemetry(RunCase):
    def test_peak_timestamps_and_near_peak_duration(self):
        mac = FakeMac()
        mac.answer_s = 4.0
        # Peak rises from 4.0 GiB at t=0..0.75, to 4.5 GiB at t=1.0..1.75, to 5.0 GiB at t>=2.0.
        mac.runner_peak = lambda t: (
            4 * GIB if t < PROBE_T + 1.0 else
            int(4.5 * GIB) if t < PROBE_T + 2.0 else
            5 * GIB
        )
        # Current footprint stays within 1% of 5 GiB from t=2.0 to t=3.25
        # (exclusive of 3.25 -> 1.25 s).
        mac.runner_footprint = lambda t: (
            int(5 * GIB * 0.995) if PROBE_T + 2.0 <= t < PROBE_T + 3.25 else 4 * GIB
        )
        r = self.execute(mac)
        self.assertEqual(r["outcome"], "ok", r["reason"])
        probe_phase = r["phases"]["probe"]
        self.assertEqual(r["peak_bytes"], 5 * GIB)
        self.assertEqual(r["peak_elapsed_s"], 2.0)
        self.assertEqual(r["peak_wall_t"], 1.8e9 + PROBE_T + 2.0)
        self.assertEqual(r["peak_near_duration_s"], 1.25)
        for key in ("peak_bytes", "peak_elapsed_s", "peak_wall_t", "peak_near_duration_s"):
            self.assertEqual(probe_phase[key], r[key])
        peak_events = [e for e in self.log if e["event"] == "runner_peak"]
        self.assertEqual([(e["peak_bytes"], e["elapsed_s"]) for e in peak_events],
                         [(4 * GIB, 0.0), (int(4.5 * GIB), 1.0), (5 * GIB, 2.0)])
        summaries = [e for e in self.log if e["event"] == "runner_peak_summary"]
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["peak_near_duration_s"], 1.25)
        self.assertEqual(summaries[0]["peak_elapsed_s"], 2.0)
        self.assertEqual(summaries[0]["peak_wall_t"], 1.8e9 + PROBE_T + 2.0)

    def test_compressor_events_logged_only_on_change_and_deltas_preserved(self):
        mac = FakeMac()
        mac.answer_s = 3.0
        mac.compressions = lambda t: (
            0 if t < PROBE_T + 1.0 else
            150 if t < PROBE_T + 2.0 else
            400
        )
        mac.decompressions = lambda t: 0 if t < PROBE_T + 2.0 else 40
        r = self.execute(mac)
        self.assertEqual(r["outcome"], "ok", r["reason"])
        events = [e for e in self.log if e["event"] == "compressor_event"]
        self.assertEqual(
            [(e["phase"], e["mono"] - PROBE_T, e["delta_compressions"], e["delta_decompressions"])
             for e in events],
            [("probe", 1.0, 150, 0), ("probe", 2.0, 250, 40)],
        )
        self.assertEqual(r["phases"]["probe"]["delta_compressions"], 400)
        self.assertEqual(r["phases"]["probe"]["delta_decompressions"], 40)

    def test_probe_polling_frequency_for_compressor_and_peak(self):
        mac = FakeMac()
        mac.answer_s = 3.0
        peak_times = []
        deps = mac.deps()
        orig_peak = deps.peak

        def tracked_peak(pid):
            peak_times.append(mac.t)
            return orig_peak(pid)

        deps.peak = tracked_peak
        mac.deps = lambda: deps
        r = self.execute(mac)
        self.assertEqual(r["outcome"], "ok", r["reason"])
        # Peak is polled at 4 Hz (0.25 s) >= 1 Hz during the 3 s probe.
        peak_gaps = [b - a for a, b in zip(peak_times, peak_times[1:], strict=False)]
        self.assertTrue(peak_gaps)
        self.assertLessEqual(max(peak_gaps), 1.0)
        # Samples (available, free, compressor counters) are polled at the tick rate in the probe.
        # The base sample before the request shares its time with the first probe sample.
        probe_samples = sorted({s["mono"] for s in self.samples("probe")
                                if PROBE_T <= s["mono"] <= PROBE_T + 3.0})
        sample_gaps = [b - a for a, b in zip(probe_samples, probe_samples[1:], strict=False)]
        self.assertTrue(sample_gaps)
        self.assertEqual(set(sample_gaps), {probe.PROBE_TICK_S})

    def test_probe_reads_sys_footprint_with_each_sample_and_wall_time(self):
        mac = FakeMac()
        mac.answer_s = 3.0
        r = self.execute(mac)
        self.assertEqual(r["outcome"], "ok", r["reason"])
        points = r["sys_footprint_probe_samples"]
        offsets = [p["offset_s"] for p in points]
        self.assertEqual(offsets[0], 0.0)
        self.assertEqual(offsets[-1], 3.0)
        self.assertEqual({b - a for a, b in zip(offsets, offsets[1:], strict=False)},
                         {probe.PROBE_SAMPLE_PERIOD_S})
        # Windows keep their own series; the probe does not add points to them.
        self.assertEqual(len(r["sys_footprint_pre_samples"]), 4)
        self.assertEqual(len(r["sys_footprint_post_samples"]), 4)

    def test_every_probe_measurement_has_all_footprint_fields_and_compressor_counter(self):
        mac = FakeMac()
        mac.answer_s = 3.0
        r = self.execute(mac)
        self.assertEqual(r["outcome"], "ok", r["reason"])
        points = r["sys_footprint_probe_samples"]
        self.assertEqual(len(points), 13)  # 0.0 .. 3.0 s at PROBE_SAMPLE_PERIOD_S
        expected_keys = {"offset_s", "wall", "compressor_stored_pages", *probe.SYS_FOOTPRINT_FIELDS}
        for p in points:
            with self.subTest(offset=p["offset_s"]):
                self.assertEqual(set(p), expected_keys)
                self.assertEqual(p["wall"], 1.8e9 + PROBE_T + p["offset_s"])
                for name in probe.SYS_FOOTPRINT_FIELDS:
                    self.assertEqual(p[name], mac.sys_footprint_mb[name] * MIB)
                # The counter is read in the same sample as the footprint, so it matches that time.
                self.assertEqual(p["compressor_stored_pages"],
                                 mac.compressor_stored(PROBE_T + p["offset_s"]))
        self.assertGreater(len({p["compressor_stored_pages"] for p in points}), 1)

    def test_missing_footprint_field_is_stored_as_none(self):
        mac = FakeMac()
        del mac.sys_footprint_mb["sys_wired"]
        r = self.execute(mac)
        self.assertEqual(r["outcome"], "ok", r["reason"])
        points = r["sys_footprint_probe_samples"]
        self.assertTrue(points)
        for p in points:
            self.assertIsNone(p["sys_wired"])
            self.assertEqual(p["sys_footprint"], 9146 * MIB)


class Commands(unittest.TestCase):
    def test_only_the_listed_commands_pass(self):
        runner = SubprocessRunner(5.0)
        with mock.patch("mmo.runner.subprocess.run") as run:
            for argv in (["launchctl", "disable", "gui/501/x"], ["purge"], ["kill", "1"],
                         ["memory_pressure"], ["sysctl", "-w", "vm.x=1"], ["ollama", "serve"],
                         ["ollama", "run", probe.MODEL], ["ollama", "stop", "other"],
                         ["pgrep", "-f", "x"], ["pgrep", "-P", "1", "-f", "x"],
                         ["pgrep", "-a", "-f", "x"], []):
                with self.subTest(argv=argv), self.assertRaises(PolicyViolation):
                    runner.run(argv)
            run.assert_not_called()

    def test_program_patterns(self):
        cases = {
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome": "browser",
            "/Applications/Cursor.app/Contents/Frameworks/Cursor Helper.app/x": "ide",
            "/Users/testuser/Applications/Visual Studio Code.app/Contents/MacOS/Code": "ide",
            "/Applications/OrbStack.app/Contents/MacOS/OrbStack": "orbstack",
            "/System/Library/x/CursorUIViewService.xpc/Contents/MacOS/CursorUIViewService": None,
            "/Library/PrivilegedHelperTools/dev.orbstack.OrbStack.privhelper": None,
            "/bin/bash -c open /Applications/OrbStack.app/": None,
        }
        for command, expected in cases.items():
            found = [a for a, p in probe.APP_PATTERNS.items() if re.search(p, command)]
            self.assertEqual(found, [expected] if expected else [], command)


class CommandLine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.out = self.tmp / "logs"

    def main(self, mac, *args, level="L0"):
        return probe.main(["--level", level, "--block", "4", "--out-dir", str(self.out), *args],
                          mac.deps())

    def test_directory_and_files_are_private(self):
        self.assertEqual(self.main(FakeMac()), probe.EXIT_OK)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        files = sorted(self.out.iterdir())
        json_file = next(self.out.glob("*.json"))
        stem = json_file.stem
        self.assertEqual(
            [f.name for f in files],
            sorted([
                f"{stem}.json",
                f"{stem}.jsonl",
                f"{stem}.peak-footprint.txt",
                f"{stem}.peak-vm_stat.txt",
            ]),
        )
        for path in files:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        result = json.loads(json_file.read_text())
        self.assertEqual(result["outcome"], "ok")
        self.assertEqual(result["probe_type"], "4096-short")  # the default
        lines = [json.loads(ln) for ln in (self.out / f"{stem}.jsonl").read_text().splitlines()]
        self.assertEqual(lines[-1]["event"], "result")

    def test_peak_raw_outputs_saved_from_peak_tick_only(self):
        mac = FakeMac()
        mac.answer_s = 3.0
        mac.runner_peak = lambda t: (
            4 * GIB if t < PROBE_T + 1.0 else
            5 * GIB if t < PROBE_T + 2.0 else
            5 * GIB
        )
        original = mac.run

        def run(argv):
            if tuple(argv) == ("footprint", "--sysFootprint") and mac.t >= PROBE_T:
                tag = f"{mac.t - PROBE_T:.2f}"
                raw = (
                    f"    boot_carveout:   1000 MB\n"
                    f"    sys_wired:   3000 MB\n"
                    f"    sys_unwired:   5146 MB\n"
                    f"    sys_footprint:   9146 MB\n"
                    f"    # raw_marker={tag}\n"
                )
                return Result(0, raw, "")
            return original(argv)

        mac.run = run
        self.assertEqual(self.main(mac), probe.EXIT_OK)
        json_file = next(self.out.glob("*.json"))
        stem = json_file.stem
        fp_path = self.out / f"{stem}.peak-footprint.txt"
        vm_path = self.out / f"{stem}.peak-vm_stat.txt"
        self.assertEqual(stat.S_IMODE(fp_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(vm_path.stat().st_mode), 0o600)
        self.assertIn("# raw_marker=1.00\n", fp_path.read_text())
        vm_text = vm_path.read_text()
        self.assertTrue(vm_text.startswith("Mach Virtual Memory Statistics:"))
        expected_stored = mac.compressor_stored(PROBE_T + 1.0)
        self.assertIn(f"Pages stored in compressor: {expected_stored}.\n", vm_text)
        result = json.loads(json_file.read_text())
        self.assertNotIn("peak_footprint_raw", result)
        self.assertNotIn("peak_vm_stat_raw", result)

    def test_no_peak_raw_files_when_probe_not_started(self):
        self.assertEqual(self.main(FakeMac(), level="L3"), probe.EXIT_REFUSED)
        self.assertEqual(list(self.out.glob("*.peak-*.txt")), [])

    def test_mismatch_exits_with_refusal_and_leaves_a_record(self):
        self.assertEqual(self.main(FakeMac(), level="L3"), probe.EXIT_REFUSED)
        record = json.loads(next(self.out.glob("*.json")).read_text())
        self.assertEqual(record["reason"], "level_mismatch")

    def result_and_log(self):
        result = json.loads(next(self.out.glob("*.json")).read_text())
        log = next(self.out.glob("*.jsonl")).read_text().splitlines()
        return result, [json.loads(line) for line in log]

    def test_pause_after_the_probe_is_at_least_120_s_and_recorded(self):
        for failed in (False, True):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as tmp:
                self.out = Path(tmp) / "logs"
                mac = FakeMac()
                mac.engine_error = "http_500" if failed else None
                self.main(mac)
                result, log = self.result_and_log()
                self.assertGreaterEqual(result["post_run_pause_s"], 120)
                self.assertLessEqual(result["post_run_pause_s"], 180)
                self.assertEqual(log[-1]["post_run_pause_s"], result["post_run_pause_s"])
                pause = log[-2]
                self.assertEqual((pause["name"], pause["outcome"]),
                                 ("post_run_pause", result["outcome"]))
                self.assertGreaterEqual(log[-1]["t"] - pause["t"], 120)

    def test_interrupted_pause_keeps_the_result_and_the_real_duration(self):
        mac = FakeMac()
        original = mac.sleep

        def sleep(seconds):
            if seconds == probe.POST_RUN_PAUSE_S:
                original(7)
                raise KeyboardInterrupt
            original(seconds)
        mac.sleep = sleep
        self.assertEqual(self.main(mac), probe.EXIT_OK)
        self.assertEqual(self.result_and_log()[0]["post_run_pause_s"], 7)

    def test_drift_is_a_refusal_without_a_pause(self):
        mac = FakeMac()
        mac.available = lambda t: 8 * GIB - (GIB if t % 360 >= 90 else 0)
        self.assertEqual(self.main(mac), probe.EXIT_REFUSED)
        result, _ = self.result_and_log()
        self.assertEqual(result["refusal_code"], "non_stationary_before")
        self.assertIsNone(result["post_run_pause_s"])
        self.assertEqual((mac.t, mac.generations), (540, []))
        self.assertIn("non_stationary_before", mac.messages[-1])

    def test_refusal_json_keeps_all_pre_attempts_and_last_pre_metrics(self):
        mac = FakeMac()
        mac.path = lambda pid: "/opt/homebrew/bin/node" if pid == 5001 else \
            "/Applications/Other.app/Contents/MacOS/Other"
        mac.extra_processes = lambda t: {5001: 260 * MIB} if 50 <= t <= 150 else {}
        mac.pressure = lambda t: 2 if 200 <= t < 350 else 1
        mac.swap_mb = lambda t: 0.0 if t < 200 else (40.0 if t < 400 else 45.0)
        mac.swapouts = lambda t: 0 if t < 200 else (50 if t < 400 else 57)
        self.assertEqual(self.main(mac), probe.EXIT_REFUSED)
        result, _ = self.result_and_log()
        self.assertEqual(result["refusal_code"], "non_stationary_before")
        self.assertEqual([a["attempt"] for a in result["pre_attempts"]], [1, 2])
        self.assertEqual(result["pre_attempts"][0]["processes_appeared"],
                         [{"pid": 5001, "footprint_bytes": 260 * MIB, "name": "node"}])
        self.assertEqual(
            (result["max_pressure_level"], result["delta_swap_mb"], result["delta_swapouts"]),
            (1, 5.0, 7))

    def test_open_or_foreign_directories_are_refused_unchanged(self):
        self.out.mkdir()
        self.out.chmod(0o755)
        mac = FakeMac()
        self.assertEqual(self.main(mac), probe.EXIT_REFUSED)
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o755)
        self.assertEqual((list(self.out.iterdir()), mac.calls), ([], []))

    def test_library_logs_and_the_repository_are_refused(self):
        logs = self.tmp / "Library" / "Logs"
        logs.mkdir(parents=True)
        with mock.patch.object(probe.Path, "home", return_value=self.tmp):
            for path in (logs, logs / "mmo", ROOT / "never-created"):
                with self.subTest(path=path), self.assertRaises(probe.OutDirError):
                    probe.prepare_out_dir(path)
                self.assertEqual(path.exists(), path == logs)

    def parse_timeout(self, *extra):
        config, _ = probe.parse_args(["--level", "L1", "--action", "close", "--app", "browser",
                                      "--block", "4", "--out-dir", "x", *extra])
        return config.action_timeout_s

    def test_action_timeout_default_and_value(self):
        self.assertEqual(self.parse_timeout(), 120)
        for value in (1, 300, 900):
            self.assertEqual(self.parse_timeout("--action-timeout-s", str(value)), value)

    def test_action_timeout_rejects_bad_values(self):
        for value in ("0", "-5", "901", "1.5", "abc", ""):
            with self.subTest(value=value), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as caught:
                self.parse_timeout(f"--action-timeout-s={value}")
            self.assertEqual(caught.exception.code, 2)

    def test_action_timeout_sets_the_waiting_window(self):
        mac = FakeMac()
        self.assertNotEqual(self.main(mac, "--action", "close", "--app", "browser",
                                      "--action-timeout-s", "300", level="L1"), probe.EXIT_OK)
        result, log = self.result_and_log()
        self.assertEqual((result["reason"], result["action_timeout_s"]),
                         ("action_not_completed", 300))
        self.assertIn("Ожидание до 300 с.", result["action_prompt"]["text"])
        self.assertTrue(any(x["event"] == "action_prompt_event" for x in log))
        self.assertEqual(mac.t, ACTION_T + 300)

    def test_contradictory_arguments(self):
        for level, args in (("L0", ["--action", "close", "--app", "browser"]),
                            ("L1", ["--action", "close"]),
                            ("L1", ["--app", "browser"]),
                            ("L1", ["--action", "close", "--app", "ide"]),
                            ("L1", ["--action", "open", "--app", "browser"]),
                            ("L0", ["--block", "../x"])):
            with self.subTest(level=level, args=args), self.assertRaises(SystemExit), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.main(FakeMac(), *args, level=level)
        self.assertFalse(self.out.exists())


class Stream(unittest.TestCase):
    """The real HTTP client against a local stand-in for Ollama."""

    def serve(self, lines, hang=False, status=200):
        release = threading.Event()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(status)
                self.end_headers()
                for line in lines:
                    self.wfile.write(json.dumps(line).encode() + b"\n")
                self.wfile.flush()
                if hang:
                    release.wait(10)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(release.set)
        return probe.OllamaGeneration({"model": "x"}, 5, server.server_address)

    def wait(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(condition())

    def test_answer(self):
        g = self.serve([{"response": ""}, {"response": "a"}, {"done": True, "eval_count": 1}])
        self.wait(g.done)
        self.assertIsNone(g.error)
        self.assertEqual(g.final, {"done": True, "eval_count": 1})
        self.assertIsNotNone(g.ttft_s)

    def test_cancel_wakes_a_blocked_read(self):
        g = self.serve([{"response": "a"}], hang=True)
        self.wait(lambda: g.ttft_s is not None)
        self.assertFalse(g.done())
        started = time.monotonic()
        g.cancel()
        self.assertLess(time.monotonic() - started, 2)
        self.assertTrue(g.done())
        self.assertIsNone(g.final)

    def test_failures(self):
        for lines, status, error in (([{"error": "x"}], 200, "engine_error"),
                                     ([], 404, "http_404"),
                                     ([{"response": "a"}], 200, "stream_ended_early")):
            g = self.serve(lines, status=status)
            self.wait(g.done)
            self.assertEqual(g.error, error)


if __name__ == "__main__":
    unittest.main()
