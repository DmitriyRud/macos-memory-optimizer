"""An installed package has no docs directory and keeps the history of 9b (audit P1-3)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from helpers import ROOT
from llm_helpers import DISK_9B, QWEN_4B, QWEN_9B, config_9b, write_store
from mmo import llm_estimate as le
from mmo.overhead import INTERRUPTED_RUNS, engine_overhead
from test_estimate_cli import EstimateCase

KEYS = ("bytes", "calibrated", "evidence_class", "evidence_note", "interrupted_count",
        "risk_peak_lower_bound_bytes")
PEAK_9B = 11_880_536_712  # 11.06 GiB
PROBE = """
import json, sys
from mmo import llm_estimate, overhead
print(json.dumps({"dir": str(llm_estimate.default_llm_runs_dir()),
                  "exists": llm_estimate.default_llm_runs_dir().exists(),
                  "results": {ref: overhead.engine_overhead(ref, 4096, 1)
                              for ref in sys.argv[1:]}}))
"""


class PackageWithoutDocs(EstimateCase):
    def test_copy_made_like_the_app_bundle_gives_the_same_classes(self):
        """make-app.sh copies src/mmo/*.py into Resources/mmo-cli/mmo and nothing else."""
        script = (ROOT / "swift/scripts/make-app.sh").read_text(encoding="utf-8")
        self.assertRegex(script, re.escape('cp "${CLI_SOURCE}"/*.py "${CLI_TARGET}/"'))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "App.app/Contents/Resources/mmo-cli/mmo"
            target.mkdir(parents=True)
            for source in (ROOT / "src/mmo").glob("*.py"):
                shutil.copy(source, target)
            done = subprocess.run(  # noqa: S603 - our own interpreter and a constant script
                [sys.executable, "-B", "-c", PROBE, QWEN_9B, QWEN_4B],
                cwd=target.parent, env={"PYTHONPATH": str(target.parent)},
                capture_output=True, text=True, check=True)
        answer = json.loads(done.stdout)
        self.assertFalse(answer["exists"])
        self.assertNotIn(str(ROOT), answer["dir"])
        for ref in (QWEN_9B, QWEN_4B):
            here = engine_overhead(ref, 4096, 1, runs_dir=le.default_llm_runs_dir())
            for key in KEYS:
                with self.subTest(model=ref, key=key):
                    self.assertEqual(answer["results"][ref][key], here[key])
        nine = answer["results"][QWEN_9B]
        self.assertEqual((nine["evidence_class"], nine["interrupted_count"]), ("interrupted", 3))
        self.assertEqual(nine["risk_peak_lower_bound_bytes"], PEAK_9B)

    def test_commands_show_the_risk_without_the_reports(self):
        write_store(self.root, QWEN_9B, DISK_9B, config_9b())
        for command in ("estimate", "admit", "matrix"):
            with self.subTest(command=command):
                _, with_docs = self.estimate(QWEN_9B, command=command)
                with patch.object(le, "default_llm_runs_dir", return_value=Path("/nonexistent")):
                    _, packaged = self.estimate(QWEN_9B, command=command)
                for env in (with_docs, packaged):
                    # The matrix is advisory as a whole; its cells carry the class of the runs.
                    data = env["data"]
                    shown = data["rows"][0]["cells"][0] if command == "matrix" else data
                    self.assertEqual(shown["evidence_class"], "interrupted")
                    self.assertEqual(env["data"]["risk_peak_lower_bound"]["value"], PEAK_9B)
                self.assertNotEqual(packaged["data"].get("decision"), "ALLOW")


class PackagedRuns(unittest.TestCase):
    def reports(self) -> list[dict[str, Any]]:
        found = []
        for path in sorted(le.default_llm_runs_dir().glob("*.json")):
            entries = le._json_entries(json.loads(path.read_text(encoding="utf-8")))
            found += [e for e in entries if le.classify_run_entry(e) == "interrupted"]
        return found

    def test_packaged_interruptions_are_the_runs_of_the_reports(self):
        def key(run: dict[str, Any]) -> tuple[Any, ...]:
            return (run["model"], run["engine"], run.get("context_tokens", run.get("ctx")),
                    run["batch"], run["peak"], run["status"])

        self.assertEqual(sorted(map(key, INTERRUPTED_RUNS)), sorted(map(key, self.reports())))
        self.assertTrue(all(le.classify_run_entry(r) == "interrupted" for r in INTERRUPTED_RUNS))

    def test_runs_are_not_counted_twice_and_new_ones_are_added(self):
        self.assertEqual(engine_overhead(QWEN_9B, 4096, 1)["interrupted_count"], 3)
        with tempfile.TemporaryDirectory() as tmp:
            runs = [{**r, "peak": r["peak"] + 1} for r in (*INTERRUPTED_RUNS, INTERRUPTED_RUNS[0])]
            (Path(tmp) / "run.json").write_text(json.dumps(runs), encoding="utf-8")
            found = engine_overhead(QWEN_9B, 4096, 1, runs_dir=Path(tmp))
        self.assertEqual(found["interrupted_count"], 4)
        self.assertEqual(found["risk_peak_lower_bound_bytes"], PEAK_9B + 1)

    def test_interruptions_never_give_an_overhead_or_touch_other_models(self):
        nowhere = Path("/nonexistent")
        nine = engine_overhead(QWEN_9B, 4096, 1, runs_dir=nowhere)
        self.assertEqual((nine["bytes"], nine["calibrated"]), (None, False))
        for ref in (QWEN_4B, "other:4b", "qwen3.5:9b-q8"):
            found = engine_overhead(ref, 4096, 1, runs_dir=nowhere)
            self.assertEqual(found["interrupted_count"], 0, ref)

    def test_a_completed_run_keeps_its_class_next_to_the_known_interruptions(self):
        run = {"model": QWEN_9B, "engine": "mlx", "engine_version": "v", "weights_id": "w",
               "prefill_block": 1, "mtp": False, "ctx": 4096, "batch": 1,
               "measured_overhead_bytes": 5}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "run.json").write_text(json.dumps(run), encoding="utf-8")
            found = engine_overhead(QWEN_9B, 4096, 1, runs_dir=Path(tmp))
        self.assertEqual((found["bytes"], found["evidence_class"]), (5, "measured"))
        self.assertEqual(found["interrupted_count"], 3)
        self.assertEqual(found["risk_peak_lower_bound_bytes"], PEAK_9B)


if __name__ == "__main__":
    unittest.main()
