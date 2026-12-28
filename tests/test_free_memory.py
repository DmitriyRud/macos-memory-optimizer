"""`mmo admit`: what to free after DEFER or DENY. Process lists are fixtures, nothing is closed."""

from __future__ import annotations

import json
import os
import unittest
from typing import Any

from helpers import FAKE_HOME, SystemState, balanced_counters, parse_stdout, run_cli
from llm_helpers import DISK_4B, DISK_9B, QWEN_4B, QWEN_9B, config_4b, config_9b, write_store
from mmo import llm_estimate as le
from mmo.advice import largest_consumers, program_of
from mmo.envelope import validate_envelope
from mmo.parsers import ProcessRow
from mmo.procinfo import executable_path
from test_admit import growing
from test_estimate_cli import GPU, KV_4096, EstimateCase, roomy

MIB, GIB = le.MIB, le.GIB
CHROME = "/Applications/Google Chrome.app/Contents"
PATHS = {
    10: f"{CHROME}/MacOS/Google Chrome",
    11: f"{CHROME}/Frameworks/X.framework/Helpers/Google Chrome Helper.app/Contents/MacOS/H",
    20: "/Applications/OrbStack.app/Contents/MacOS/OrbStack Helper",
    30: f"{FAKE_HOME}/bin/testuser-tool",
    40: "/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder",
    4242: "/opt/homebrew/bin/python3.12",
}
FOOTPRINTS = {10: 900 * MIB, 11: 700 * MIB, 20: 1211 * MIB, 30: 50 * MIB, 40: 5 * GIB,
              4242: 6 * GIB}


def ps_text(pids: list[int]) -> str:
    return "".join(f"{pid:>5}     1000 Fri Dec 18 11:44:27 2026\n" for pid in pids)


def crowded() -> SystemState:
    """4.6 GiB available: neither model fits, and pid 99 has no readable footprint."""
    state = SystemState()
    state.counters = balanced_counters(free=50000, active=450000, file_backed=250000)
    state.ps = ps_text([*PATHS, 99])
    return state


class FreeMemoryCase(EstimateCase):
    def setUp(self) -> None:
        super().setUp()
        write_store(self.root, QWEN_4B, DISK_4B, config_4b())
        write_store(self.root, QWEN_9B, DISK_9B, config_9b())

    def admit(self, *args: str, state: SystemState | None = None,
              gpu: tuple[int | None, str | None] = GPU, as_json: bool = True) -> tuple[int, str]:
        argv = ["admit", *args, *(["--json"] if as_json else [])]
        if args:
            argv += ["--models-dir", str(self.root)]
        code, out, _, runner = run_cli(
            argv, state or crowded(), gpu_limit=gpu, process_paths=PATHS,
            footprint_fn=lambda pid: (FOOTPRINTS.get(pid), None if pid in FOOTPRINTS else "denied"))
        self.assertEqual(runner.forbidden_calls(), [])
        return code, out

    def data(self, *args: str, **kwargs: Any) -> dict[str, Any]:
        _, out = self.admit(*args, **kwargs)
        env = parse_stdout(out)
        self.assertEqual(validate_envelope(env), [])
        return env["data"]


class Defer(FreeMemoryCase):
    def test_missing_volume_and_largest_consumers(self):
        data = self.data(QWEN_9B)
        self.assertEqual((data["decision"], data["reason"]), ("DEFER", "NOT_ENOUGH_FREE_MEMORY"))
        block = data["free_memory"]
        available = data["estimate"]["limits"]["available_memory"]["value"]
        required = DISK_9B + KV_4096
        self.assertEqual(block["missing_to_fit"]["value"], required - available)
        self.assertGreater(block["missing_to_allow"]["value"], block["missing_to_fit"]["value"])
        self.assertIsNone(block["permanent_limit"])
        self.assertIs(block["automatic"], False)
        self.assertRegex(block["summary"], r"не хватает \d+\.\d\d GiB, с запасом 15% — ")
        names = [(c["name"], c["processes"], c["footprint"]["value"]) for c in block["consumers"]]
        self.assertEqual(names, [("Google Chrome", 2, 1600 * MIB), ("OrbStack", 1, 1211 * MIB),
                                 ("[REDACTED]-tool", 1, 50 * MIB)])
        self.assertEqual([c["footprint"]["provenance"] for c in block["consumers"]],
                         ["APPROXIMATE", "MEASURED", "MEASURED"])
        # Finder is a part of macOS and mmo itself is not a candidate.
        self.assertEqual(block["system_components"]["footprint"]["value"], 5 * GIB)
        self.assertEqual(block["coverage"], {"processes": 6, "footprint_available": 5})

    def test_freeing_the_named_volume_really_gives_an_allow(self):
        missing = self.data(QWEN_4B)["free_memory"]["missing_to_allow"]["value"]
        state = crowded()
        state.counters["free"] += missing // 16384 + 1
        state.counters["active"] -= missing // 16384 + 1
        data = self.data(QWEN_4B, state=state)
        self.assertEqual(data["decision"], "ALLOW")
        self.assertIsNone(data["free_memory"])

    def test_growth_with_enough_room_names_no_invented_volume(self):
        block = self.data(QWEN_4B, state=growing("pageouts"))["free_memory"]
        self.assertEqual(block["missing_to_allow"]["value"], 0)
        self.assertIn("рассчитать нельзя", block["summary"])

    def test_without_a_model_the_volume_is_unknown_but_consumers_are_listed(self):
        state = crowded()
        state.sysctl["kern.memorystatus_vm_pressure_level"] = "2"
        block = self.data(state=state)["free_memory"]
        self.assertEqual(block["missing_to_fit"]["provenance"], "UNKNOWN")
        self.assertEqual(block["consumers"][0]["name"], "Google Chrome")

    def test_text_mode(self):
        _, out = self.admit(QWEN_9B, as_json=False)
        self.assertIn("что освободить: не хватает ", out)
        self.assertIn("  Google Chrome: 1.56 GiB [APPROXIMATE], процессов: 2\n", out)
        self.assertIn("mmo ничего не закрывает", out)
        self.assertNotIn("testuser", out)


class Deny(FreeMemoryCase):
    def test_critical_pressure_lists_consumers(self):
        state = crowded()
        state.sysctl["kern.memorystatus_vm_pressure_level"] = "4"
        data = self.data(QWEN_4B, state=state)
        self.assertEqual((data["decision"], data["reason"]), ("DENY", "CRITICAL"))
        self.assertGreater(data["free_memory"]["missing_to_fit"]["value"], 0)
        self.assertEqual(len(data["free_memory"]["consumers"]), 3)

    def test_model_above_a_permanent_limit_is_not_helped_by_closing_programs(self):
        data = self.data(QWEN_9B, gpu=(6 * GIB, None))
        self.assertEqual((data["decision"], data["reason"]), ("DENY", "MODEL_TOO_LARGE"))
        block = data["free_memory"]
        self.assertEqual(block["permanent_limit"], "gpu_limit")
        self.assertIn("освобождение памяти не поможет", block["summary"])
        self.assertGreater(block["missing_to_fit"]["value"], 0)
        _, out = self.admit(QWEN_9B, gpu=(6 * GIB, None), as_json=False)
        self.assertNotIn("Google Chrome", out)


class OtherAnswers(FreeMemoryCase):
    def test_allow_and_unknown_have_no_block(self):
        for args, state, decision in ((QWEN_4B, roomy(), "ALLOW"), (QWEN_9B, roomy(), "UNKNOWN")):
            data = self.data(args, state=state)
            self.assertEqual((data["decision"], data["free_memory"]), (decision, None))

    def test_failed_ps_keeps_the_answer(self):
        state = crowded()
        original = state.handle
        state.handle = lambda argv: None if argv[0] == "ps" else original(argv)
        code, out = self.admit(QWEN_9B, state=state)
        env = json.loads(out)
        self.assertEqual((code, env["data"]["decision"]), (0, "DEFER"))
        self.assertEqual(env["data"]["free_memory"]["consumers"], [])
        self.assertIn("processes_unavailable", [w["code"] for w in env["warnings"]])


class Consumers(unittest.TestCase):
    def test_remote_access_is_marked(self):
        rows = {5: ProcessRow(5, 1, 1.0), 6: ProcessRow(6, 1, 1.0)}
        paths = {5: "/Applications/TeamViewer.app/Contents/MacOS/TeamViewer",
                 6: "/Applications/Notes Plus.app/Contents/MacOS/Notes Plus"}
        result = largest_consumers(lambda: rows, lambda pid: (pid, None), paths.get, self_pid=1)
        self.assertEqual([(c["name"], c["remote_access"]) for c in result["consumers"]],
                         [("Notes Plus", False), ("TeamViewer", True)])

    def test_program_names(self):
        for path, expected in (
            (PATHS[11], ("Google Chrome", False)),
            (PATHS[40], ("Finder", True)),
            ("/System/Cryptexes/App/System/Applications/Safari.app/Contents/MacOS/Safari",
             ("Safari", False)),
            ("/System/Applications/Mail.app/Contents/MacOS/Mail", ("Mail", False)),
            ("/usr/libexec/trustd", ("trustd", True)),
            ("/usr/local/bin/ollama", ("ollama", False)),
        ):
            self.assertEqual(program_of(path), expected, path)

    def test_native_path_of_this_process_has_no_arguments(self):
        path = executable_path(os.getpid())
        self.assertTrue(path and os.path.isfile(path), path)
        self.assertIsNone(executable_path(2**30))

    def test_reused_pid_is_not_counted(self):
        reads = [{7: ProcessRow(7, 1, 100.0), 8: ProcessRow(8, 1, 100.0)},
                 {7: ProcessRow(7, 1, 200.0), 8: ProcessRow(8, 1, 100.0)}]
        result = largest_consumers(lambda: reads.pop(0), lambda pid: (100, None),
                                   lambda pid: None, self_pid=1)
        self.assertEqual([c["pids"] for c in result["consumers"]], [[8]])
        self.assertIsNone(result["consumers"][0]["name"])


if __name__ == "__main__":
    unittest.main()
