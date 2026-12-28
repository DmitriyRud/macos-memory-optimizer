"""Service-Management.md and Safety-Policy.md: identity, protection, dry-run plan."""

import unittest

from helpers import BUILD, FAKE_HOME, FIXTURES
from mmo.metrics import VERIFIED_BUILDS
from mmo.parsers import ProcessRow, Signature, parse_print_disabled
from mmo.plan import ALLOWED_ACTIONS, build_plan, recheck
from mmo.services import (
    Definition,
    DomainInputs,
    build_inventory,
    classify,
    definition_from_plist,
    instance_changed,
)

THIRD_PARTY = Signature("ABCDE12345", False)
APPLE_SIG = Signature(None, True)


def defn(label, path, exe="/Applications/X.app/Contents/MacOS/helper", **kw):
    data = {"Label": label, "ProgramArguments": [exe], "RunAtLoad": True}
    data.update(kw)
    return definition_from_plist(path, data, FAKE_HOME)


def inventory(defs, *, domain="gui/501", overrides=None, loaded=None, overrides_complete=True,
              loaded_complete=True, signatures=None, build=BUILD, procs=None, footprint=None):
    sigs = signatures or {}
    procs_seq = list(procs) if procs else [{}]

    def processes():
        return procs_seq.pop(0) if len(procs_seq) > 1 else procs_seq[0]

    return build_inventory(
        DomainInputs(domain, defs, overrides or {}, overrides_complete, loaded or {},
                     loaded_complete),
        build=build, verified_builds=VERIFIED_BUILDS,
        signature_fn=lambda p: sigs.get(p, THIRD_PARTY),
        footprint_fn=footprint or (lambda pid: (None, "denied")),
        processes=processes)


def by_label(records):
    return {(r["domain"], r["label"]): r for r in records}


USER_AGENT = f"{FAKE_HOME}/Library/LaunchAgents/com.vendor.agent.plist"
LOCAL_AGENT = "/Library/LaunchAgents/com.other.updater.plist"


class Classification(unittest.TestCase):
    def test_ssv_cryptex_and_apple_library_are_protected(self):
        for path in ("/System/Library/LaunchAgents/com.apple.Dock.plist",
                     "/System/Cryptexes/App/System/Library/LaunchAgents/com.apple.Safari.plist",
                     "/Library/Apple/System/Library/LaunchDaemons/com.apple.XProtect.daemon.plist"):
            with self.subTest(path=path):
                label = path.rsplit("/", 1)[1][:-6]
                p = classify(label, [defn(label, path)], None, BUILD, VERIFIED_BUILDS)
                self.assertEqual(p.cls, "PROTECTED")

    def test_xprotect_is_security_component(self):
        label = "com.apple.XProtect.daemon.scan"
        d = defn(label, f"/Library/Apple/System/Library/LaunchDaemons/{label}.plist")
        self.assertIn("security_component", classify(label, [d], None, BUILD, VERIFIED_BUILDS)
                      .reasons)

    def test_com_apple_label_outside_apple_locations_is_identity_mismatch(self):
        label = "com.apple.fake.updater"
        d = defn(label, f"{FAKE_HOME}/Library/LaunchAgents/{label}.plist")
        self.assertEqual(classify(label, [d], APPLE_SIG, BUILD, VERIFIED_BUILDS).cls,
                         "IDENTITY_MISMATCH")

    def test_apple_location_with_third_party_signature_is_mismatch(self):
        label = "com.apple.weird"
        d = defn(label, f"/System/Library/LaunchAgents/{label}.plist")
        self.assertEqual(classify(label, [d], THIRD_PARTY, BUILD, VERIFIED_BUILDS).cls,
                         "IDENTITY_MISMATCH")

    def test_unreadable_conflicting_or_missing_definition_is_unknown(self):
        bad = Definition(plist_path=USER_AGENT, source_class="USER", read_error="plist unreadable")
        self.assertEqual(classify("x", [bad], None, BUILD, VERIFIED_BUILDS).cls, "UNKNOWN")
        two = [defn("x", USER_AGENT), defn("x", LOCAL_AGENT)]
        self.assertEqual(classify("x", two, THIRD_PARTY, BUILD, VERIFIED_BUILDS).reasons,
                         ["definition_conflict"])
        self.assertEqual(classify("x", [], None, BUILD, VERIFIED_BUILDS).cls, "UNKNOWN")

    def test_unsigned_or_unresolved_executable_is_unknown(self):
        d = defn("com.vendor.agent", USER_AGENT)
        self.assertEqual(classify("com.vendor.agent", [d], Signature(None, None, "x"), BUILD,
                                  VERIFIED_BUILDS).cls, "UNKNOWN")
        rel = defn("com.vendor.agent", USER_AGENT, exe="helper")
        self.assertEqual(classify("com.vendor.agent", [rel], THIRD_PARTY, BUILD,
                                  VERIFIED_BUILDS).cls, "UNKNOWN")

    def test_kb_critical_and_build_binding(self):
        d = defn("com.crowdstrike.falcon.UserAgent", LOCAL_AGENT)
        self.assertEqual(classify("com.crowdstrike.falcon.UserAgent", [d], THIRD_PARTY, BUILD,
                                  VERIFIED_BUILDS).cls, "CRITICAL")
        self.assertEqual(classify("com.crowdstrike.falcon.UserAgent", [d], THIRD_PARTY,
                                  "26A001", VERIFIED_BUILDS).cls, "NEEDS_VERIFICATION")

    def test_unverified_build_downgrades_to_needs_verification(self):
        d = defn("com.vendor.agent", USER_AGENT)
        self.assertEqual(classify("com.vendor.agent", [d], THIRD_PARTY, "26A001",
                                  VERIFIED_BUILDS).cls, "NEEDS_VERIFICATION")


    def test_25g429_third_party_is_unprotected_and_old_kb_entry_needs_verification(self):
        d = defn("com.vendor.agent", USER_AGENT)
        self.assertEqual(classify("com.vendor.agent", [d], THIRD_PARTY, "25G429",
                                  VERIFIED_BUILDS).cls, "UNPROTECTED")
        label = "com.crowdstrike.falcon.UserAgent"
        self.assertEqual(classify(label, [defn(label, LOCAL_AGENT)], THIRD_PARTY, "25G429",
                                  VERIFIED_BUILDS).cls, "NEEDS_VERIFICATION")


class Inventory(unittest.TestCase):
    def test_same_label_in_two_domains_is_not_merged(self):
        gui = inventory([defn("com.vendor.x", LOCAL_AGENT)], domain="gui/501")
        system = inventory([defn("com.vendor.x", "/Library/LaunchDaemons/com.vendor.x.plist")],
                           domain="system")
        recs = by_label(gui + system)
        self.assertIn(("gui/501", "com.vendor.x"), recs)
        self.assertIn(("system", "com.vendor.x"), recs)
        self.assertEqual(len(recs), 2)

    def test_absent_vs_explicit_enabled(self):
        recs = by_label(inventory(
            [defn("a.b.c", USER_AGENT), defn("d.e.f", LOCAL_AGENT)],
            overrides={"d.e.f": "EXPLICIT_ENABLED"}))
        self.assertEqual(recs[("gui/501", "a.b.c")]["override"], "ABSENT")
        self.assertEqual(recs[("gui/501", "a.b.c")]["effective_policy"], "ENABLED_BY_DEFAULT")
        self.assertEqual(recs[("gui/501", "d.e.f")]["override"], "EXPLICIT_ENABLED")

    def test_absent_respects_disabled_key(self):
        recs = inventory([defn("a.b.c", USER_AGENT, Disabled=True)])
        self.assertEqual(recs[0]["effective_policy"], "DISABLED_BY_DEFINITION")

    def test_override_read_error_is_unknown(self):
        recs = inventory([defn("a.b.c", USER_AGENT)], overrides_complete=False)
        self.assertEqual(recs[0]["override"], "UNKNOWN")
        self.assertEqual(recs[0]["effective_policy"], "UNKNOWN")

    def test_incomplete_listing_does_not_prove_absence(self):
        recs = inventory([defn("a.b.c", USER_AGENT)], loaded_complete=False)
        self.assertIsNone(recs[0]["loaded"])
        self.assertEqual(recs[0]["running"]["state"], "UNKNOWN")

    def test_loaded_without_pid_may_wait_for_event(self):
        recs = inventory([defn("a.b.c", USER_AGENT)], loaded={"a.b.c": None})
        self.assertTrue(recs[0]["loaded"])
        self.assertEqual(recs[0]["running"]["state"], "NOT_RUNNING")
        self.assertIn("inference", recs[0]["running"]["note"])

    def test_footprint_bound_only_to_same_instance(self):
        row = ProcessRow(700, 4096, 1000.0)
        same = inventory([defn("a.b.c", USER_AGENT)], loaded={"a.b.c": 700},
                         procs=[{700: row}, {700: row}], footprint=lambda pid: (12345, None))
        self.assertEqual(same[0]["footprint"]["value"], 12345)
        restarted = inventory([defn("a.b.c", USER_AGENT)], loaded={"a.b.c": 700},
                              procs=[{700: row}, {700: ProcessRow(700, 4096, 2000.0)}],
                              footprint=lambda pid: (12345, None))
        self.assertEqual(restarted[0]["footprint"]["provenance"], "UNKNOWN")
        self.assertIn("instance changed", restarted[0]["footprint"]["reason"])

    def test_start_change_with_same_pid_is_new_instance(self):
        a = {"running": {"pid": 700, "start": "2026-12-18T10:00:00Z"}}
        b = {"running": {"pid": 700, "start": "2026-12-18T11:00:00Z"}}
        self.assertTrue(instance_changed(a, b))
        self.assertFalse(instance_changed(a, dict(a)))

    def test_identity_tuple_fields(self):
        rec = inventory([defn("a.b.c", USER_AGENT)])[0]
        self.assertEqual(set(rec["identity"]), {"domain", "label", "plist_path",
                                                "executable_path", "team_id",
                                                "apple_platform_binary"})
        self.assertEqual(rec["identity"]["team_id"], "ABCDE12345")

    def test_baseline_overrides_feed_inventory_without_merging_domains(self):
        gui_t = parse_print_disabled((FIXTURES / "baseline_print_disabled_gui.txt").read_text())
        recs = inventory([], overrides=gui_t.entries)
        self.assertEqual(len(recs), 12)
        self.assertTrue(all(r["protection"]["class"] == "UNKNOWN" for r in recs))


class Plan(unittest.TestCase):
    def setUp(self):
        self.defs = [
            defn("com.vendor.agent", USER_AGENT),
            defn("com.other.updater", LOCAL_AGENT),
            defn("com.apple.Dock.agent", "/System/Library/LaunchAgents/com.apple.Dock.plist"),
            defn("com.apple.fake", f"{FAKE_HOME}/Library/LaunchAgents/com.apple.fake.plist"),
            defn("com.crowdstrike.ua", "/Library/LaunchAgents/com.crowdstrike.ua.plist"),
            defn("com.kept.one", "/Library/LaunchAgents/com.kept.one.plist"),
            defn("com.orig.enabled", "/Library/LaunchAgents/com.orig.enabled.plist"),
            defn("com.orig.disabled", "/Library/LaunchAgents/com.orig.disabled.plist"),
        ]
        self.overrides = {"com.orig.enabled": "EXPLICIT_ENABLED",
                          "com.orig.disabled": "EXPLICIT_DISABLED"}
        self.records = inventory(self.defs, overrides=self.overrides,
                                 loaded={"com.vendor.agent": 900, "ghost.label": None})

    def test_s1_candidates_and_exclusions(self):
        p = build_plan(self.records, domain="gui/501", keep=frozenset({"com.kept.one"}))
        self.assertEqual(sorted(i["label"] for i in p["items"]),
                         ["com.other.updater", "com.vendor.agent"])
        reasons = {e["label"]: e["reason"] for e in p["excluded"]}
        self.assertEqual(reasons["com.apple.Dock.agent"], "PROTECTED")
        self.assertEqual(reasons["com.apple.fake"], "IDENTITY_MISMATCH")
        self.assertEqual(reasons["com.crowdstrike.ua"], "CRITICAL")
        self.assertEqual(reasons["ghost.label"], "UNKNOWN")
        self.assertEqual(reasons["com.kept.one"], "USER_KEEP")
        self.assertEqual(reasons["com.orig.enabled"], "ORIGINAL_OVERRIDE")
        self.assertEqual(reasons["com.orig.disabled"], "ALREADY_DISABLED_BY_ORIGINAL_OVERRIDE")

    def test_remote_access_and_own_collector_are_never_planned(self):
        vnc = [f"com.realvnc.vncserver.{name}" for name in ("peruser", "prelogin")]
        own = "local.mmo.collect"
        defs = [defn(label, f"/Library/LaunchAgents/{label}.plist", exe="/Library/vnc/vncagent")
                for label in vnc]
        defs += [defn(own, f"{FAKE_HOME}/Library/LaunchAgents/{own}.plist",
                      exe="/opt/homebrew/bin/python3.12"),
                 defn("com.vendor.agent", USER_AGENT)]
        # An entry of the knowledge base is CRITICAL only on the build it was verified on.
        for build, reason in (("25G450", "CRITICAL"), ("25G429", "NEEDS_VERIFICATION"),
                              (BUILD, "NEEDS_VERIFICATION")):
            with self.subTest(build=build):
                p = build_plan(inventory(defs, build=build), domain="gui/501")
                self.assertEqual([i["label"] for i in p["items"]], ["com.vendor.agent"])
                self.assertEqual({e["label"]: e["reason"] for e in p["excluded"]},
                                 {vnc[0]: reason, vnc[1]: reason, own: "OWN_SERVICE"})

    def test_known_remote_access_programs_are_never_planned_on_any_build(self):
        known = {
            "com.teamviewer.teamviewer": "/Applications/TeamViewer.app/Contents/MacOS/TeamViewer",
            "com.philandro.anydesk.Frontend": "/Applications/AnyDesk.app/Contents/MacOS/AnyDesk",
            "com.anydesk.helper": "/opt/x",
            "com.realvnc.vncserver.peruser": "/Library/vnc/vncagent",
            "org.chromium.chromoting": "/Library/PrivilegedHelperTools/ChromeRemoteDesktopHost",
            "com.edovia.screens.connect": "/opt/x",
            # Unknown labels of the same kind of program, recognised by the program path.
            "com.helper.one": "/Applications/Screens 5.app/Contents/MacOS/Screens 5",
            "com.helper.two": "/Applications/RustDesk.app/Contents/MacOS/RustDesk",
        }
        defs = [defn(label, f"/Library/LaunchAgents/{label}.plist", exe=exe)
                for label, exe in known.items()]
        # Similar names that are not remote access.
        plain = {"com.vendor.agent": "/opt/agent",
                 "com.vendor.screens": "/Applications/Screensaver.app/Contents/MacOS/s"}
        defs += [defn(label, f"/Library/LaunchAgents/{label}.plist", exe=exe)
                 for label, exe in plain.items()]
        for build in sorted(VERIFIED_BUILDS):
            with self.subTest(build=build):
                records = inventory(defs, build=build)
                classes = {r["label"]: r["protection"]["class"] for r in records}
                for label in known:
                    self.assertIn(classes[label], ("CRITICAL", "NEEDS_VERIFICATION"), label)
                p = build_plan(records, domain="gui/501")
                self.assertEqual(sorted(i["label"] for i in p["items"]), sorted(plain))

    def test_needs_verification_excluded_on_unverified_build(self):
        recs = inventory(self.defs, build="26A001")
        p = build_plan(recs, domain="gui/501")
        self.assertEqual(p["items"], [])
        self.assertIn("NEEDS_VERIFICATION", {e["reason"] for e in p["excluded"]})

    def test_system_domain_is_never_planned(self):
        recs = inventory([defn("com.vendor.d", "/Library/LaunchDaemons/com.vendor.d.plist")],
                         domain="system")
        self.assertEqual(recs[0]["protection"]["class"], "UNPROTECTED")
        p = build_plan(recs, domain="system")
        self.assertEqual(p["items"], [])
        self.assertEqual(p["excluded"][0]["reason"], "SYSTEM_DOMAIN")

    def test_plan_is_a_preview_without_token_and_without_commands(self):
        p = build_plan(self.records, domain="gui/501")
        self.assertTrue(p["dry_run"])
        self.assertFalse(p["apply_available"])  # the CLI allows it only with a token
        self.assertIsNone(p["confirmation"])
        self.assertTrue(p["requires_per_run_confirmation"])
        self.assertFalse(p["graph_complete"])
        for item in p["items"]:
            self.assertIn(item["action"], ALLOWED_ACTIONS)
            self.assertFalse(item["recovery"]["exact_rollback"])
            text = repr(item)
            for word in ("launchctl", "sudo", "kill", "bootout", "pluginkit"):
                self.assertNotIn(word, text)
            self.assertIn("not touched", item["change"]["running_process"])

    def test_recheck_detects_state_change_after_preview(self):
        p = build_plan(self.records, domain="gui/501")
        self.assertEqual(recheck(p, self.records), [])
        changed = inventory(self.defs, overrides=dict(self.overrides,
                                                      **{"com.vendor.agent": "EXPLICIT_ENABLED"}),
                            loaded={"com.vendor.agent": 900, "ghost.label": None})
        self.assertEqual(recheck(p, changed)[0]["label"], "com.vendor.agent")
        self.assertEqual(recheck(p, [])[0]["reason"], "job disappeared")

    def test_plan_lists_uncovered_launch_mechanisms(self):
        # F-18: the plan itself must state what the inventory does not cover.
        p = build_plan(self.records, domain="gui/501")
        text = " ".join(p["limitations"])
        for name in ("LoginItems", "SMAppService", "PlugInKit", "XPC"):
            self.assertIn(name, text)

    def test_original_overrides_are_never_changed(self):
        p = build_plan(self.records, domain="gui/501")
        planned = {i["label"] for i in p["items"]}
        self.assertFalse(planned & set(self.overrides))
        for item in p["items"]:
            self.assertEqual(item["change"]["override"]["from"], "ABSENT")


if __name__ == "__main__":
    unittest.main()
