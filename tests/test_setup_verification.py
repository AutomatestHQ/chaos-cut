"""Verified dates on every lock entry, the update check (mocked upstream) and the A/B replacement rule."""
import datetime as dt
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "setup"))
import _lock  # noqa: E402
import _verify as V  # noqa: E402

TODAY = dt.date(2026, 12, 12)


def entry(eid, rev="aaa", verified=True, **kw):
    e = {"id": eid, "kind": "hf", "repo": "o/" + eid, "revision": rev, "files": [{"path": "m.bin", "url": "https://x/m.bin", "sha256": "11" * 32}],
         "verification": "verified" if verified else "unverified", "verified_at": "2026-12-01", "verified_by": "t", "verified_on": "box",
         "evidence": "tests/test_setup_verification.py" if verified else "unverified"}
    e.update(kw)
    return e


def state(*entries):
    return {f"docs/setup/models.lock.json::{e['id']}": {"entry": e, "sig": V.pin_sig(e), "file": "docs/setup/models.lock.json", "id": e["id"]} for e in entries}


def record(rid, cand_rev="bbb", inc_rev="aaa", eid="m1", method="benchmark_regression", result="pass", **kw):
    r = {"id": rid, "candidate": {"id": eid, "pin": {"revision": cand_rev}}, "incumbent": {"id": eid, "pin": {"revision": inc_rev}}, "date": "2026-12-12",
         "method": method, "metrics": {"wer": {"candidate": 0.1, "incumbent": 0.12}}, "result": result, "approver": {"name": "Shorts Director", "role": "agent"}}
    r.update(kw)
    return r


class RealLocks(unittest.TestCase):
    def test_every_entry_has_verification_fields(self):
        entries, records, errs = V.load_state(V.Source(None, REPO))
        self.assertEqual(errs, [])
        self.assertGreater(len(entries), 80)
        self.assertEqual(V.schema_problems(entries, REPO), [])

    def test_sidecar_covers_every_requirements_pin_file(self):
        side = json.loads((REPO / V.SIDECAR).read_text())["files"]
        for p in ("scripts/setup/requirements/nano.txt", "scripts/setup/requirements/dfn3.txt", "requirements-lock.txt"):
            self.assertIn(p, side)
        for p in (REPO / "scripts/setup/requirements").glob("*.txt"):
            self.assertIn(str(p.relative_to(REPO)), side, "every requirements/*.txt needs verification metadata")

    def test_unverified_entries_are_flagged_not_hidden(self):
        entries, _, _ = V.load_state(V.Source(None, REPO))
        un = V.unverified(entries)
        self.assertTrue(un, "the checked-in locks still carry unverified entries to flag")
        for k in un:
            self.assertRegex(entries[k]["entry"]["evidence"], r"^(unverified|pinned-from-.+)$")

    def test_checked_in_state_passes_policy_against_itself(self):
        new, records, _ = V.load_state(V.Source(None, REPO))
        f, w, n = V.evaluate(new, new, records, TODAY)
        self.assertEqual(f, [])

    def test_ab_records_dir_valid(self):
        _, records, _ = V.load_state(V.Source(None, REPO))
        for rid, rec in records.items():
            self.assertEqual(V.validate_record(rid, rec), [])


class SchemaChecks(unittest.TestCase):
    def test_missing_field_and_fake_evidence(self):
        e = entry("m1")
        del e["verified_on"]
        self.assertTrue(V.validate_entry("k", e, REPO))
        e = entry("m1", evidence="unverified")
        self.assertTrue(any("no real evidence" in p for p in V.validate_entry("k", e, REPO)))
        e = entry("m1", evidence="tests/does_not_exist.py")
        self.assertTrue(any("not in the repo" in p for p in V.validate_entry("k", e, REPO)))
        e = entry("m1", verified=False, evidence="made up")
        self.assertTrue(V.validate_entry("k", e, REPO))
        self.assertEqual(V.validate_entry("k", entry("m1", verified=False, evidence="pinned-from-workstation-2026-12-12"), REPO), [])

    def test_skill_local_lock_schema_dict_form_conforms(self):
        """skills/transcription/models.lock.json keys models by name; the same five fields go on each entry."""
        doc = {"models": {"whisper-large-v3": {"kind": "hf", "repo": "Systran/faster-whisper-large-v3", "revision": "e" * 40,
                                               "files": [{"file": "model.bin", "sha256": "ab" * 32, "bytes": 5}],
                                               "verification": "verified", "verified_at": "2026-12-12", "verified_by": "Shorts Director", "verified_on": "linux-gpu-workstation",
                                               "evidence": "shared/house-standards.json#asr"}}}
        with tempfile.TemporaryDirectory(dir=REPO) as t:
            root = Path(t)
            (root / "skills/transcription").mkdir(parents=True)
            (root / "skills/transcription/models.lock.json").write_text(json.dumps(doc))
            (root / "shared").mkdir()
            (root / "shared/house-standards.json").write_text("{}")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            entries, _, errs = V.load_state(V.Source(None, root))
            self.assertEqual(errs, [])
            key = "skills/transcription/models.lock.json::whisper-large-v3"
            self.assertIn(key, entries)
            self.assertEqual(entries[key]["sig"]["files"]["model.bin"]["sha256"], "ab" * 32)
            self.assertEqual(V.schema_problems(entries, root), [])
            del doc["models"]["whisper-large-v3"]["verified_at"]
            (root / "skills/transcription/models.lock.json").write_text(json.dumps(doc))
            entries, _, _ = V.load_state(V.Source(None, root))
            self.assertTrue(V.schema_problems(entries, root))


class AbPolicy(unittest.TestCase):
    def ev(self, base, new, records):
        return V.evaluate(state(*base), state(*new), records, TODAY)

    def test_unchanged_passes(self):
        f, w, n = self.ev([entry("m1")], [entry("m1")], {})
        self.assertEqual((f, w), ([], []))

    def test_changed_pin_without_record_fails(self):
        f, _, _ = self.ev([entry("m1")], [entry("m1", rev="bbb")], {})
        self.assertTrue(any("needs ab_record" in x for x in f), f)

    def test_changed_sha_without_record_fails(self):
        new = entry("m1")
        new["files"][0]["sha256"] = "22" * 32
        f, _, _ = self.ev([entry("m1")], [new], {})
        self.assertTrue(any("needs ab_record" in x for x in f), f)

    def test_missing_record_file_fails(self):
        f, _, _ = self.ev([entry("m1")], [entry("m1", rev="bbb", ab_record="r1", evidence="r1")], {})
        self.assertTrue(any("does not exist" in x for x in f), f)

    def test_failing_record_fails(self):
        new = entry("m1", rev="bbb", ab_record="r1", evidence="docs/setup/ab-records/r1.json")
        f, _, _ = self.ev([entry("m1")], [new], {"r1": record("r1", result="fail")})
        self.assertTrue(any("FAILED" in x for x in f), f)

    def test_passing_record_passes(self):
        new = entry("m1", rev="bbb", ab_record="r1", evidence="docs/setup/ab-records/r1.json (r1)")
        f, w, n = self.ev([entry("m1")], [new], {"r1": record("r1")})
        self.assertEqual((f, w), ([], []))
        self.assertTrue(any("passing A/B" in x for x in n))

    def test_record_for_other_pins_fails(self):
        new = entry("m1", rev="ccc", ab_record="r1", evidence="r1")
        f, _, _ = self.ev([entry("m1")], [new], {"r1": record("r1", cand_rev="bbb")})
        self.assertTrue(any("candidate pin" in x for x in f), f)
        new = entry("m1", rev="bbb", ab_record="r1", evidence="r1")
        f, _, _ = self.ev([entry("m1")], [new], {"r1": record("r1", inc_rev="zzz")})
        self.assertTrue(any("merge-base pin" in x for x in f), f)

    def test_blind_perceptual_needs_owner_and_blind(self):
        rec = record("r1", method="blind_perceptual")
        self.assertTrue(any("owner" in x for x in V.validate_record("r1", rec)))
        rec = record("r1", method="blind_perceptual", approver={"name": "the owner", "role": "owner"}, blind=True)
        self.assertEqual(V.validate_record("r1", rec), [])
        new = entry("m1", rev="bbb", ab_record="r1", evidence="r1")
        f, _, _ = self.ev([entry("m1")], [new], {"r1": record("r1", method="blind_perceptual")})
        self.assertTrue(f)

    def test_new_entry_needs_no_ab(self):
        f, w, _ = self.ev([entry("m1")], [entry("m1"), entry("m2", rev="zzz")], {})
        self.assertEqual((f, w), ([], []))

    def test_new_entry_missing_fields_fails_schema(self):
        e = entry("m2")
        del e["evidence"]
        self.assertTrue(V.schema_problems(state(e), REPO))

    def test_replaces_requires_record(self):
        new = entry("m2", replaces="m1")
        f, _, _ = self.ev([entry("m1")], [entry("m1"), new], {})
        self.assertTrue(any("needs ab_record" in x for x in f), f)
        rec = record("r1", eid="m2")
        rec["incumbent"] = {"id": "m1", "pin": {"revision": "aaa"}}
        rec["candidate"] = {"id": "m2", "pin": {"revision": "aaa"}}
        new = entry("m2", replaces="m1", ab_record="r1", evidence="r1")
        f, _, _ = self.ev([entry("m1")], [entry("m1"), new], {"r1": rec})
        self.assertEqual(f, [])

    def test_removed_verified_entry_needs_record(self):
        f, _, _ = self.ev([entry("m1")], [], {})
        self.assertTrue(any("removed/replaced" in x for x in f), f)
        f, _, n = self.ev([entry("m1")], [], {"r1": record("r1")})
        self.assertEqual(f, [])

    def test_unverified_base_entries_are_free_to_change(self):
        f, _, _ = self.ev([entry("m1", verified=False)], [entry("m1", rev="bbb", verified=False)], {})
        self.assertEqual(f, [])

    def test_security_exemption_passes_with_warning(self):
        rec = record("sec1", method="security_exemption", result="exempt", cve="CVE-2026-12345", ab_due="2026-12-20")
        rec.pop("metrics")
        self.assertEqual(V.validate_record("sec1", rec), [])
        new = entry("m1", rev="bbb", ab_record="sec1", evidence="sec1")
        f, w, _ = self.ev([entry("m1")], [new], {"sec1": rec})
        self.assertEqual(f, [])
        self.assertTrue(w and "SECURITY" in w[0] and "CVE-2026-12345" in w[0])
        late = V.evaluate(state(entry("m1")), state(new), {"sec1": dict(rec, ab_due="2026-12-01")}, TODAY)[1]
        self.assertIn("OVERDUE", late[0])

    def test_security_exemption_must_name_cve(self):
        rec = record("sec1", method="security_exemption", result="exempt", ab_due="2026-12-20")
        self.assertTrue(any("CVE" in x for x in V.validate_record("sec1", rec)))

    def test_requirements_pin_change_needs_record(self):
        base = {"k": {"entry": {"id": "req.txt", "verification": "verified"}, "sig": {"packages": V.req_packages("torch==2.6.0\nnumpy==2.5.5\n")}, "file": "s", "id": "req.txt"}}
        new = {"k": {"entry": {"id": "req.txt", "verification": "verified", "evidence": "x"}, "sig": {"packages": V.req_packages("torch==2.7.0\nnumpy==2.5.5\n")}, "file": "s", "id": "req.txt"}}
        f, _, _ = V.evaluate(base, new, {}, TODAY)
        self.assertTrue(any("needs ab_record" in x for x in f), f)
        # adding a package is a new pin, not a replacement
        new2 = {"k": dict(new["k"], sig={"packages": V.req_packages("torch==2.6.0\nnumpy==2.5.5\nscipy==1.0\n")})}
        self.assertEqual(V.evaluate(base, new2, {}, TODAY)[0], [])

    def test_version_note_migration_blocks_all_bypasses_and_allows_only_exact_pairs(self):
        import hashlib
        from unittest import mock

        bypasses = [
            ("1.0 (torch 2.15.0)", "1.0 (torchaudio 2.15.0)"),
            ("1.0 (CUDA 13.2)", "1.0 (CPU 13.2)"),
            ("1.0 (commit abcdef)", "1.0 (commit deadbeef)"),
            ("1.0 (a)\n", "1.0 (b)"),
            ("1.0 (branch main)", "1.0 (branch nightly)"),
            ("1.0 (Apache-2.0)", "1.0 (GPL-3.0)"),
            ("1.0 (stable)", "1.0 (alpha)"),
            (">=6.1 (box 7.1.6 Debian 13, host-a 6.1.1 Ubuntu 24.04)", ">=6.1 (box 7.1.6 Debian 13, workstation 6.1.1 Ubuntu 24.04)"),
            (">=6.1 (box 7.1.6 Debian 13, workstation 6.1.1 Ubuntu 24.04)", ">=6.1 (box 7.1.6 Debian 13, workstation 6.1.2 Ubuntu 24.04)"),
            (">=6.1 (box 7.1.6 Debian 13, workstation 6.1.1 Ubuntu 24.04)", ">=6.2 (box 7.1.6 Debian 13, workstation 6.1.1 Ubuntu 24.04)"),
        ]
        for bv, nv in bypasses:
            self.assertFalse(V._version_note_only_change(bv, nv), f"bypass allowed: {bv!r} -> {nv!r}")
            f, _, _ = self.ev([entry("pkg", rev="", version=bv)], [entry("pkg", rev="", version=nv)], {})
            self.assertTrue(any("needs ab_record" in x for x in f), (bv, nv, f))

        old_v, new_v = ">=6.1 (old-host 6.1.1)", ">=6.1 (workstation 6.1.1)"
        pair = (hashlib.sha256(old_v.encode("utf-8")).hexdigest(), hashlib.sha256(new_v.encode("utf-8")).hexdigest())
        with mock.patch.object(V, "_WORDING_MIGRATION_PAIR_DIGESTS", frozenset({pair})):
            self.assertTrue(V._version_note_only_change(old_v, new_v))
            self.assertFalse(V._version_note_only_change(old_v + "\n", new_v))
            self.assertFalse(V._version_note_only_change(old_v, new_v + "\n"))
            f_ok, _, _ = self.ev([entry("ffmpeg", rev="", version=old_v)], [entry("ffmpeg", rev="", version=new_v)], {})
            self.assertEqual(f_ok, [])


class GitIntegration(unittest.TestCase):
    def git(self, root, *a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=root, check=True, capture_output=True)

    def test_cli_against_merge_base(self):
        import check_ab_policy as C
        with tempfile.TemporaryDirectory(dir=REPO) as t:
            root = Path(t)
            (root / "docs/setup").mkdir(parents=True)
            lock = {"models": [entry("m1")], "binaries": [], "fonts": []}
            (root / "docs/setup/models.lock.json").write_text(json.dumps(lock))
            (root / "docs/setup/dependencies.json").write_text(json.dumps({"items": []}))
            (root / "tests").mkdir()
            (root / "tests/test_setup_verification.py").write_text("")
            self.git(root, "init", "-q")
            self.git(root, "add", "."), self.git(root, "commit", "-qm", "base")
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
            logs = []
            self.assertEqual(C.run(base, TODAY, root, logs.append), 0, logs)
            lock["models"][0]["revision"] = "bbb"
            (root / "docs/setup/models.lock.json").write_text(json.dumps(lock))
            logs = []
            self.assertEqual(C.run(base, TODAY, root, logs.append), 1, logs)
            self.assertTrue(any("needs ab_record" in x for x in logs))


class FakeUpstream:
    def __init__(self, answers, fail=()):
        self.answers, self.fail, self.calls = answers, fail, []

    def __call__(self, url, raw=False):
        from check_updates import Offline
        self.calls.append(url)
        if any(f in url for f in self.fail):
            raise Offline("down")
        for k, v in self.answers.items():
            if k in url:
                return v
        raise Offline("no answer " + url)


class UpdateCheck(unittest.TestCase):
    def setUp(self):
        import check_updates
        self.cu = check_updates
        self.lock, self.deps = _lock.load(), _lock.load_deps()
        self.before = [(REPO / p).read_bytes() for p in ("docs/setup/models.lock.json", "docs/setup/dependencies.json")]

    def tearDown(self):
        after = [(REPO / p).read_bytes() for p in ("docs/setup/models.lock.json", "docs/setup/dependencies.json")]
        self.assertEqual(self.before, after, "check_updates must never change a lock")

    def test_newer_and_current_reported(self):
        nano = next(e for e in self.lock["models"] if e["id"] == "chatterbox-nano")
        up = FakeUpstream({"ResembleAI/chatterbox-nano": {"sha": "f" * 40, "lastModified": "2026-12-20T00:00:00Z"},
                           "pypi.org/pypi/numpy": {"info": {"version": "9.9.9"}}, "pypi.org/pypi/scipy": {"info": {"version": "1.18.1"}}})
        rows = {r["id"]: r for r in self.cu.run(self.lock, self.deps, up, TODAY, 90, {"chatterbox-nano", "numpy", "scipy"})}
        self.assertEqual(rows["chatterbox-nano"]["status"], "newer")
        self.assertEqual(rows["chatterbox-nano"]["upstream"], "f" * 40)
        self.assertEqual(rows["numpy"]["status"], "newer")
        self.assertEqual(rows["scipy"]["status"], "current")
        self.assertEqual(nano["revision"], "71ccd1d0081b430592cea481f4307e764e07bc64")

    def test_stale_window(self):
        future = dt.date(2027, 6, 1)
        rows = {r["id"]: r for r in self.cu.run(self.lock, self.deps, FakeUpstream({}), future, 90, {"chatterbox-nano"})}
        self.assertIn("stale", rows["chatterbox-nano"]["status"])
        rows = {r["id"]: r for r in self.cu.run(self.lock, self.deps, FakeUpstream({}), future, 90000, {"chatterbox-nano"})}
        self.assertNotIn("stale", rows["chatterbox-nano"]["status"])

    def test_offline_degrades_gracefully(self):
        rows = self.cu.run(self.lock, self.deps, FakeUpstream({}, fail=("",)), TODAY, 90)
        self.assertGreater(len(rows), 40)
        self.assertTrue(all("unreachable" in r["status"] or "not-checkable" in r["status"] for r in rows))
        self.assertTrue(any(r["status"] == "unreachable" or r["status"].startswith("unreachable") for r in rows))

    def test_bad_upstream_answer_does_not_crash(self):
        up = FakeUpstream({"pypi.org": {"unexpected": 1}})
        rows = self.cu.run(self.lock, self.deps, up, TODAY, 90, {"numpy"})
        self.assertIn("unreachable", rows[0]["status"])

    def test_git_installed_python_entry_checks_github_not_pypi(self):
        # earshot is installed from github.com/Leonxlnx/earshot; the PyPI project of that name is unrelated and must not be queried
        up = FakeUpstream({"api.github.com/repos/Leonxlnx/earshot/releases/latest": {"tag_name": "v1.0.0", "assets": []},
                           "pypi.org/pypi/earshot": {"info": {"version": "1.2.2"}}})
        rows = self.cu.run(self.lock, self.deps, up, TODAY, 90, {"earshot"})
        self.assertEqual(rows[0]["status"].split("+")[0], "current")
        self.assertFalse(any("pypi.org" in u for u in up.calls))

    def test_release_without_the_pinned_asset_is_not_newer(self):
        e = next(x for x in self.lock["models"] if x["id"] == "realesrgan-x4plus-anime-6b")
        asset = e["files"][0]["url"].rsplit("/", 1)[-1]
        rows = self.cu.run(self.lock, self.deps, FakeUpstream({"xinntao/Real-ESRGAN": {"tag_name": "v9.9.9", "assets": []}}), TODAY, 90, {e["id"]})
        self.assertNotIn("newer", rows[0]["status"])
        rows = self.cu.run(self.lock, self.deps, FakeUpstream({"xinntao/Real-ESRGAN": {"tag_name": "v9.9.9", "assets": [{"name": asset}]}}), TODAY, 90, {e["id"]})
        self.assertIn("newer", rows[0]["status"])

    def test_gitleaks_pin_read_from_lock(self):
        gl = next(x for x in self.deps["items"] if x["id"] == "gitleaks")
        rows = self.cu.run(self.lock, self.deps, FakeUpstream({"gitleaks/gitleaks": {"tag_name": "v" + gl["version"], "assets": []}}), TODAY, 90, {"gitleaks"})
        self.assertEqual(rows[0]["pinned"], gl["version"])
        self.assertNotIn("newer", rows[0]["status"])

    def test_font_change_detected_by_hash(self):
        font = next(e for e in self.lock["fonts"] if e["id"] == "font-press-start-2p")
        rows = self.cu.run(self.lock, self.deps, lambda url, raw=False: b"different bytes", TODAY, 90, {"font-press-start-2p"})
        self.assertEqual(rows[0]["status"], "newer")
        self.assertEqual(font["files"][0]["sha256"], "034c77f1f05ec89421e4a63f0e3a4ca1ecf852cc6d2bf611f126f275728e017d")

    def test_cli_offline_writes_reports_and_exit_codes(self):
        with tempfile.TemporaryDirectory(dir=REPO) as t:
            md, js = Path(t) / "r.md", Path(t) / "r.json"
            self.assertEqual(self.cu.main(["--offline", "--md", str(md), "--json", str(js)], today=TODAY), 0)
            data = json.loads(js.read_text())
            self.assertTrue(data["rows"] and md.read_text().startswith("# Dependency update report"))
            self.assertEqual(self.cu.main(["--offline", "--strict", "--stale-days", "0", "--md", str(md)], today=dt.date(2027, 1, 1)), 1)

    def test_npm_package_json_drift_fails_ab_policy_issue_127(self):
        import check_ab_policy as C

        side = json.loads((REPO / V.SIDECAR).read_text())["files"]
        for npm_rel in V.NPM_PIN_FILES:
            self.assertIn(npm_rel, side)

        with tempfile.TemporaryDirectory(dir=REPO) as t:
            root = Path(t)
            (root / "docs/setup/ab-records").mkdir(parents=True)
            (root / "scripts/setup/requirements").mkdir(parents=True)
            (root / "skills/remotion-vertical-short/templates").mkdir(parents=True)
            (root / "shared/templates/automatest-launch-video/mc-launch").mkdir(parents=True)
            (root / "tests").mkdir()
            (root / "tests/test_setup_verification.py").write_text("")
            (root / "tests/test_render_contract.py").write_text("")
            (root / "docs/setup/models.lock.json").write_text(json.dumps({"models": [], "binaries": [], "fonts": []}))
            (root / "docs/setup/dependencies.json").write_text(json.dumps({"items": []}))
            pkg_rel = "skills/remotion-vertical-short/templates/package.json"
            mc_rel = "shared/templates/automatest-launch-video/mc-launch/package.json"
            (root / pkg_rel).write_text(json.dumps({"dependencies": {"remotion": "4.0.550"}}))
            (root / mc_rel).write_text(json.dumps({"dependencies": {"@motion-canvas/core": "3.17.2"}}))
            side_doc = {
                "schema": "vp-requirements-verification/v1",
                "files": {
                    pkg_rel: {
                        "verification": "verified", "verified_at": "2026-12-18",
                        "verified_by": "test", "verified_on": "box",
                        "evidence": "tests/test_setup_verification.py",
                    },
                    mc_rel: {
                        "verification": "verified", "verified_at": "2026-12-18",
                        "verified_by": "test", "verified_on": "box",
                        "evidence": "tests/test_render_contract.py",
                    },
                },
            }
            (root / V.SIDECAR).write_text(json.dumps(side_doc))
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"], cwd=root, check=True)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True).stdout.strip()

            logs = []
            self.assertEqual(C.run(base, TODAY, root, logs.append), 0, logs)

            # Unrecorded version drift in package.json must FAIL check_ab_policy
            (root / pkg_rel).write_text(json.dumps({"dependencies": {"remotion": "4.0.551"}}))
            logs = []
            self.assertEqual(C.run(base, TODAY, root, logs.append), 1, logs)
            self.assertTrue(any("needs ab_record" in x for x in logs), logs)

    def test_npm_overrides_extracted_and_enforced_by_ab_policy(self):
        pkg_text = json.dumps({
            "dependencies": {"@motion-canvas/core": "3.17.2", "vite": "6.4.6"},
            "overrides": {
                "ws": "8.23.4",
                "@motion-canvas/vite-plugin": {"vite": "$vite"},
            },
        })
        parsed = V.npm_packages(pkg_text)
        self.assertEqual(parsed["@motion-canvas/core"], "3.17.2")
        self.assertEqual(parsed["overrides:ws"], "8.23.4")
        self.assertEqual(parsed["overrides:@motion-canvas/vite-plugin>vite"], "$vite")

        def _state(doc):
            return {
                "s::pkg.json": {
                    "entry": {"id": "pkg.json", "verification": "verified", "evidence": "x"},
                    "sig": {"packages": V.npm_packages(json.dumps(doc))},
                    "file": "s",
                    "id": "pkg.json",
                }
            }

        base_doc = {
            "dependencies": {"vite": "6.4.6"},
            "overrides": {
                "ws": "8.23.4",
                "@motion-canvas/vite-plugin": {"vite": "$vite"},
            },
        }
        mod_doc = {
            "dependencies": {"vite": "6.4.6"},
            "overrides": {
                "ws": "8.23.5",
                "@motion-canvas/vite-plugin": {"vite": "$vite"},
            },
        }
        rem_doc = {
            "dependencies": {"vite": "6.4.6"},
            "overrides": {
                "@motion-canvas/vite-plugin": {"vite": "$vite"},
            },
        }
        add_doc = {
            "dependencies": {"vite": "6.4.6"},
            "overrides": {
                "ws": "8.23.4",
                "@motion-canvas/vite-plugin": {"vite": "$vite"},
                "rollup": "4.50.0",
            },
        }
        for label, cand in (("modify", mod_doc), ("remove", rem_doc), ("add", add_doc)):
            f, _, _ = V.evaluate(_state(base_doc), _state(cand), {}, TODAY)
            self.assertTrue(any("needs ab_record" in x for x in f), (label, f))

        # Adding a normal direct dependency (non-override) remains allowed
        add_dep_doc = {
            "dependencies": {"vite": "6.4.6", "clsx": "2.1.1"},
            "overrides": base_doc["overrides"],
        }
        self.assertEqual(V.evaluate(_state(base_doc), _state(add_dep_doc), {}, TODAY)[0], [])


if __name__ == "__main__":
    unittest.main()
