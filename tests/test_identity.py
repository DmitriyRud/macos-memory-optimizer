"""ALLOW needs real weight files and the very build that was measured (audit P0-1)."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from helpers import OLLAMA_APP, FakeFS, parse_stdout, run_cli
from llm_helpers import (
    DISK_4B,
    PARAMS_4B,
    QWEN_4B,
    QWEN_4B_CONFIG,
    config_4b,
    header_4b,
    safetensors_bytes,
    write_store,
)
from mmo import identity
from mmo import llm_estimate as le
from mmo import model_sources as ms
from mmo.consumer import admission_permits
from mmo.identity import OLLAMA_INFO_PLIST, Observed, check, installed_engine_version
from mmo.overhead import CALIBRATION_PROFILE
from test_admit_overhead import with_available
from test_estimate_cli import GPU

PROFILE = le.CalibrationProfile(**CALIBRATION_PROFILE)
SAME = Observed(PROFILE.weights_id, PROFILE.engine_version)
NOTHING_GIVEN = le.CalibrationProfile()
NEWER_APP = {OLLAMA_INFO_PLIST: {"CFBundleShortVersionString": "0.41.0"}}
ALL_PROFILE_OPTIONS = (
    "--engine", CALIBRATION_PROFILE["engine"],
    "--engine-version", CALIBRATION_PROFILE["engine_version"],
    "--weights-id", CALIBRATION_PROFILE["weights_id"],
    "--prefill-block", str(CALIBRATION_PROFILE["prefill_block"]),
    "--mtp", "false",
)


class Admit(unittest.TestCase):
    """A calm Mac with 10 GiB available: only the evidence can stop the ALLOW."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def admit(self, *args: str, app: dict[str, Any] | None = None) -> dict[str, Any]:
        argv = ["admit", QWEN_4B, *args, "--models-dir", str(self.root), "--json"]
        code, out, _, _ = run_cli(argv, with_available(10 * le.GIB), gpu_limit=GPU,
                                  fs=FakeFS(dict(OLLAMA_APP if app is None else app)))
        env = parse_stdout(out)
        self.assertEqual(env["exit_code"], code)
        return env

    def measured_store(self) -> None:
        """The synthetic manifest takes the place of the measured artifact."""
        write_store(self.root, QWEN_4B, DISK_4B, config_4b())
        found = ms.artifact_id(QWEN_4B, self.root)
        patcher = patch.object(ms, "artifact_id", return_value=PROFILE.weights_id)
        self.assertNotEqual(found, PROFILE.weights_id)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_closed(self, env: dict[str, Any], reason: str) -> None:
        data = env["data"]
        self.assertEqual((data["decision"], data["reason"]), ("UNKNOWN", reason))
        self.assertEqual((data["answer"], env["exit_code"]), ("неизвестно", 3))
        self.assertEqual(data["window"]["decision"], "ALLOW")
        self.assertEqual(data["estimate"]["fit"]["status"], "FITS")
        self.assertEqual(data["evidence_class"], "advisory")
        self.assertEqual(data["estimate"]["evidence_class"], "advisory")
        self.assertFalse(admission_permits(json.dumps(env), env["exit_code"]))

    def test_calculated_weights_never_allow(self):
        config = ("--config", str(QWEN_4B_CONFIG))
        for name, args in {
            "config and bits": (*config, "--weight-bits", "4"),
            "params and bits": (*config, "--params", str(PARAMS_4B), "--weight-bits", "4"),
            # 16 bits are COMPUTED, not APPROXIMATE, and still no file was seen.
            "exact width": (*config, "--params", "2000000000", "--weight-bits", "16"),
            "all profile options": (*config, "--params", str(PARAMS_4B), "--weight-bits", "4",
                                    *ALL_PROFILE_OPTIONS),
        }.items():
            with self.subTest(source=name):
                env = self.admit(*args)
                self.assert_closed(env, "WEIGHTS_NOT_CONFIRMED")
                self.assertIs(env["data"]["estimate"]["weights_confirmed"], False)
                self.assertIn("weights_not_confirmed", [w["code"] for w in env["warnings"]])
                self.assertIn("рассчитан по формуле", env["data"]["explanation"])

    def test_manifest_without_the_weight_files_does_not_allow(self):
        self.measured_store()
        blob = max((self.root / "blobs").iterdir(), key=lambda p: p.stat().st_size)
        for change in (lambda: blob.write_bytes(b"torn"), blob.unlink):
            change()
            env = self.admit()
            self.assert_closed(env, "WEIGHTS_NOT_CONFIRMED")
            self.assertTrue(env["data"]["estimate"]["calibration_identity"]["confirmed"])

    def test_a_config_by_hand_cannot_shrink_the_kv_cache_of_the_real_model(self):
        self.measured_store()
        path = self.root / "small.json"
        small = config_4b()
        small["text_config"]["num_key_value_heads"] = 1
        path.write_text(json.dumps(small), encoding="utf-8")
        self.assert_closed(self.admit("--config", str(path)), "WEIGHTS_NOT_CONFIRMED")
        # The same config as in the store changes nothing.
        self.assertEqual(self.admit("--config", str(QWEN_4B_CONFIG))["data"]["decision"], "ALLOW")

    def test_measured_artifact_on_the_measured_engine_is_allowed(self):
        self.measured_store()
        env = self.admit()
        self.assertEqual((env["data"]["decision"], env["exit_code"]), ("ALLOW", 0))
        self.assertTrue(admission_permits(json.dumps(env), 0))
        estimate = env["data"]["estimate"]
        self.assertTrue(estimate["weights_confirmed"])
        self.assertEqual(
            {k: v["status"] for k, v in estimate["calibration_identity"]["fields"].items()},
            {"weights_id": "observed", "engine_version": "observed", "engine": "derived",
             "prefill_block": "derived", "mtp": "derived"})

    def test_other_weights_under_the_same_name_do_not_allow(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b())  # its digest is not the measured one
        for args in ((), ALL_PROFILE_OPTIONS):
            with self.subTest(args=args[:1]):
                env = self.admit(*args)
                self.assert_closed(env, "ENGINE_OVERHEAD_UNCALIBRATED")
                self.assertIn("веса модели: измерялось sha256:3b62", env["data"]["explanation"])
                # The measured number stays as a careful guide of the size.
                self.assertEqual(env["data"]["estimate"]["engine_overhead"]["value"],
                                 3446 * le.MIB)

    def test_engine_version_is_compared_even_when_it_is_not_passed(self):
        self.measured_store()
        version = ("--engine-version", CALIBRATION_PROFILE["engine_version"])
        for name, app, args, allowed in (
            ("another version", NEWER_APP, (), False),
            ("the option cannot overrule the installed one", NEWER_APP, version, False),
            ("not found", {}, (), False),
            ("stated by the caller", {}, version, True),
            ("stated wrong", {}, ("--engine-version", "Ollama 0.41.0"), False),
            ("another MTP mode", None, ("--mtp", "true"), False),
            ("another prefill block", None, ("--prefill-block", "512"), False),
        ):
            with self.subTest(case=name):
                env = self.admit(*args, app=app)
                if allowed:
                    self.assertEqual(env["data"]["decision"], "ALLOW")
                else:
                    self.assert_closed(env, "ENGINE_OVERHEAD_UNCALIBRATED")

    def test_a_narrower_cache_cannot_lower_the_measured_peak(self):
        """The overhead was measured on top of a 16-bit cache; 8 or 4 bits have no run."""
        self.measured_store()
        allowed = self.admit()["data"]["estimate"]
        for bits in ("8", "4"):
            with self.subTest(kv_bits=bits):
                env = self.admit("--kv-bits", bits)
                self.assert_closed(env, "ENGINE_OVERHEAD_UNCALIBRATED")
                self.assertIn("оверхед измерен при KV 16 бит", env["data"]["explanation"])
                self.assertLess(env["data"]["estimate"]["required"]["value"],
                                allowed["required"]["value"])
        self.assertEqual(self.admit("--kv-bits", "32")["data"]["decision"], "ALLOW")

    def test_files_of_the_safetensors_option_have_no_known_identity(self):
        self.measured_store()
        folder = self.root / "model"
        folder.mkdir()
        (folder / "model.safetensors").write_bytes(safetensors_bytes(header_4b()))
        env = self.admit("--safetensors", str(folder), *ALL_PROFILE_OPTIONS)
        self.assert_closed(env, "ENGINE_OVERHEAD_UNCALIBRATED")
        self.assertTrue(env["data"]["estimate"]["weights_confirmed"])

    def test_consumer_needs_every_confirmation(self):
        self.measured_store()
        env = self.admit()
        estimate = env["data"]["estimate"]
        approximate = {**estimate["weights"], "provenance": "APPROXIMATE"}
        for name, change in {
            "older version": {"weights_confirmed": None},
            "no files": {"weights_confirmed": False},
            "truthy": {"weights_confirmed": 1},
            "approximate": {"weights": approximate},
            "no weights": {"weights": None},
            "no identity": {"calibration_identity": None},
            "another build": {"calibration_identity": {"confirmed": False}},
        }.items():
            with self.subTest(change=name):
                broken = {**env, "data": {**env["data"], "estimate": {**estimate, **change}}}
                self.assertFalse(admission_permits(json.dumps(broken), 0))
        warned = {**env, "warnings": [{"code": "weights_approximate", "field": "weights",
                                       "message": "x"}]}
        self.assertFalse(admission_permits(json.dumps(warned), 0))


class Check(unittest.TestCase):
    def test_unknown_or_different_fields_are_never_confirmed(self):
        self.assertTrue(check(PROFILE, NOTHING_GIVEN, SAME)["confirmed"])
        for observed, given in (
            (Observed(), NOTHING_GIVEN),
            (Observed(PROFILE.weights_id, None), NOTHING_GIVEN),
            (Observed(None, PROFILE.engine_version), NOTHING_GIVEN),
            (Observed("sha256:0", PROFILE.engine_version), NOTHING_GIVEN),
            (Observed(PROFILE.weights_id, "Ollama 0"), PROFILE),
            (Observed(None, PROFILE.engine_version), PROFILE),  # the option is not a proof
            (SAME, le.CalibrationProfile(mtp=True)),
            (SAME, le.CalibrationProfile(engine="llama.cpp")),
        ):
            with self.subTest(observed=observed, given=given):
                result = check(PROFILE, given, observed)
                self.assertFalse(result["confirmed"])
                self.assertTrue(result["reason"])

    def test_artifact_id_is_the_digest_of_the_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(ms.artifact_id(QWEN_4B, root))
            write_store(root, QWEN_4B, DISK_4B)
            raw = le.manifest_path(QWEN_4B, root).read_bytes()
            self.assertEqual(ms.artifact_id(QWEN_4B, root),
                             "sha256:" + hashlib.sha256(raw).hexdigest())

    def test_installed_engine_version(self):
        home = "/Users/x"
        own = home + OLLAMA_INFO_PLIST
        for files, expected in (
            (OLLAMA_APP, "Ollama 0.40.23"),
            ({own: {"CFBundleShortVersionString": "1.0"}}, "Ollama 1.0"),
            ({**OLLAMA_APP, own: {"CFBundleShortVersionString": "1.0"}}, None),  # which one runs?
            ({}, None),
            ({OLLAMA_INFO_PLIST: {}}, None),
            ({OLLAMA_INFO_PLIST: {"CFBundleShortVersionString": 40}}, None),
            ({OLLAMA_INFO_PLIST: ValueError("broken")}, None),
        ):
            with self.subTest(files=files):
                self.assertEqual(installed_engine_version(FakeFS(dict(files)), home), expected)
        self.assertEqual(identity.unchecked()["confirmed"], False)


if __name__ == "__main__":
    unittest.main()
