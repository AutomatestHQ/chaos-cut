#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for issue #54: Drive lifecycle safety fixes (pull/push) and doctor extra:fframes."""
from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
sys.path.insert(0, str(REPO_ROOT / "scripts/setup"))

import doctor  # noqa: E402
import gdrive_episode_lifecycle as lifecycle  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback


class _FakeDriveClient:
    """In-memory mock Drive client; touches neither network nor real Drive."""

    def __init__(
        self,
        folders: dict[str, list[dict[str, object]]] | None = None,
        *,
        chmod_downloads: dict[str, int] | None = None,
    ) -> None:
        self.folders: dict[str, list[dict[str, object]]] = {
            k: list(v) for k, v in (folders or {}).items()
        }
        self.chmod_downloads = dict(chmod_downloads or {})
        self.downloads: list[tuple[str, Path]] = []
        self.exports: list[tuple[str, Path]] = []
        self.uploads: list[tuple[str, Path]] = []
        self.trashed: list[str] = []
        self.renamed: list[tuple[str, str]] = []

    def list_children(self, folder_id: str) -> list[dict[str, object]]:
        return list(self.folders.get(folder_id, []))

    def download_binary(self, file_id: str, dst: Path) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"mock-media-bytes")
        if file_id in self.chmod_downloads:
            os.chmod(dst, self.chmod_downloads[file_id])
        self.downloads.append((file_id, dst))
        return dst

    def export_doc_text(self, file_id: str, dst: Path) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text("mock script text\n", encoding="utf-8")
        self.exports.append((file_id, dst))
        return dst

    def upload_resumable(self, folder_id: str, local_path: Path) -> dict[str, str]:
        self.uploads.append((folder_id, local_path))
        self.folders.setdefault(folder_id, []).append(
            {"id": f"up-{len(self.uploads)}", "name": local_path.name, "mimeType": "application/octet-stream"}
        )
        return {"id": f"up-{len(self.uploads)}", "name": local_path.name}

    def trash_file(self, file_id: str) -> dict[str, object]:
        self.trashed.append(file_id)
        return {"id": file_id, "trashed": True}

    def prefix_folder_name(self, folder_id: str, prefix: str = "(Done) ") -> dict[str, object]:
        self.renamed.append((folder_id, prefix))
        return {"id": folder_id, "name": f"{prefix}Episode", "changed": True}


class TestDrivePullSafety(unittest.TestCase):
    EP_ID = "1FakeEpisodeFolder001"
    ROOT_ID = "1FakeOmgRootFolder001"

    def test_rejects_traversal_and_unsafe_drive_names(self) -> None:
        bad_names = [
            "../x.wav",
            "a/b.wav",
            "/etc/passwd",
            "..",
            ".",
            r"a\b.wav",
            "",
            "bad\x00name.wav",
        ]
        items: list[dict[str, object]] = [
            {"id": f"bad-{i}", "name": name, "mimeType": "audio/wav"}
            for i, name in enumerate(bad_names)
        ]
        items.append({"id": "bad-folder", "name": "..", "mimeType": "application/vnd.google-apps.folder"})
        items.append({"id": "good-wav", "name": "voice_take.wav", "mimeType": "audio/wav"})
        fake = _FakeDriveClient({self.EP_ID: items})

        with tempfile.TemporaryDirectory() as td:
            wdir = Path(td) / "work"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                res = lifecycle.pull_raw_episode_from_drive(
                    fake,
                    self.EP_ID,
                    wdir,
                    omg_root_id=self.ROOT_ID,
                    dry_run=False,
                    recursive=True,
                )
            self.assertEqual(len(res["downloadedRawInputs"]), 1)
            self.assertEqual(Path(res["downloadedRawInputs"][0]).name, "voice_take.wav")
            self.assertTrue((wdir / "inputs" / "voice_take.wav").is_file())
            self.assertFalse((wdir / "x.wav").exists())
            self.assertEqual(len(res["rejected"]), len(bad_names) + 1)
            rejected_names = [r["name"] for r in res["rejected"]]
            for expected in ("../x.wav", "a/b.wav", "/etc/passwd", ".."):
                self.assertIn(expected, rejected_names)
            self.assertEqual(fake.trashed, [])
            self.assertEqual(res["purgedDrivePackages"], {"skipped": True})

            # CLI must exit non-zero when any name was rejected.
            out = io.StringIO()
            err_cli = io.StringIO()
            with mock.patch.object(lifecycle, "resolve_access_token", return_value="fake-tok"), \
                 mock.patch.object(lifecycle, "DriveClient", return_value=fake), \
                 contextlib.redirect_stdout(out), \
                 contextlib.redirect_stderr(err_cli):
                rc = lifecycle.main(["pull", self.EP_ID, "--workdir", str(wdir), "--dry-run"])
            self.assertNotEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(len(payload["rejected"]), len(bad_names) + 1)

    def test_dst_resolve_blocks_symlink_escape_from_inputs(self) -> None:
        fake = _FakeDriveClient(
            {
                self.EP_ID: [
                    {"id": "sub-1", "name": "escape_dir", "mimeType": "application/vnd.google-apps.folder"},
                    {"id": "good-1", "name": "ok.flac", "mimeType": "audio/flac"},
                ],
                "sub-1": [
                    {"id": "nested-1", "name": "inside.wav", "mimeType": "audio/wav"},
                ],
            }
        )
        with tempfile.TemporaryDirectory() as td:
            outside = Path(td) / "outside"
            outside.mkdir()
            wdir = Path(td) / "work"
            inputs = wdir / "inputs"
            inputs.mkdir(parents=True)
            (inputs / "escape_dir").symlink_to(outside)

            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                res = lifecycle.pull_raw_episode_from_drive(
                    fake, self.EP_ID, wdir, recursive=True, dry_run=False
                )
            self.assertEqual(len(res["rejected"]), 1)
            self.assertEqual(res["rejected"][0]["name"], "escape_dir")
            self.assertFalse((outside / "inside.wav").exists())
            self.assertTrue((inputs / "ok.flac").is_file())

    def test_recursive_refuses_executables_unless_allow_scripts(self) -> None:
        sub_id = "1FakeSubFolder00001"
        fake = _FakeDriveClient(
            {
                self.EP_ID: [
                    {"id": sub_id, "name": "pack", "mimeType": "application/vnd.google-apps.folder"},
                ],
                sub_id: [
                    {"id": "f-py", "name": "helper.py", "mimeType": "text/x-python"},
                    {"id": "f-sh", "name": "build.sh", "mimeType": "text/x-shellscript"},
                    {"id": "f-bash", "name": "run.bash", "mimeType": "text/plain"},
                    {"id": "f-exe", "name": "tool.exe", "mimeType": "application/octet-stream"},
                    {"id": "f-noext-meta", "name": "bin_meta", "mimeType": "application/octet-stream", "mode": "0755"},
                    {"id": "f-noext-disk", "name": "bin_disk", "mimeType": "audio/wav"},
                    {"id": "f-json", "name": "meta.json", "mimeType": "application/json"},
                ],
            },
            chmod_downloads={"f-noext-disk": 0o755},
        )
        with tempfile.TemporaryDirectory() as td:
            wdir = Path(td) / "work_refuse"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                res = lifecycle.pull_raw_episode_from_drive(
                    fake, self.EP_ID, wdir, recursive=True, allow_scripts=False, dry_run=False
                )
            downloaded_names = [Path(p).name for p in res["downloadedRawInputs"]]
            self.assertEqual(downloaded_names, ["meta.json"])
            rejected_names = {r["name"] for r in res["rejected"]}
            self.assertEqual(
                rejected_names,
                {"helper.py", "build.sh", "run.bash", "tool.exe", "bin_meta", "bin_disk"},
            )
            self.assertFalse((wdir / "inputs/pack/bin_disk").exists())

            # With --allow-scripts, script types are permitted.
            wdir_allow = Path(td) / "work_allow"
            fake_allow = _FakeDriveClient(
                {
                    self.EP_ID: [
                        {"id": sub_id, "name": "pack", "mimeType": "application/vnd.google-apps.folder"},
                    ],
                    sub_id: [
                        {"id": "f-py", "name": "helper.py", "mimeType": "text/x-python"},
                        {"id": "f-sh", "name": "build.sh", "mimeType": "text/x-shellscript"},
                        {"id": "f-bash", "name": "run.bash", "mimeType": "text/plain"},
                        {"id": "f-json", "name": "meta.json", "mimeType": "application/json"},
                    ],
                }
            )
            out = io.StringIO()
            with mock.patch.object(lifecycle, "resolve_access_token", return_value="fake-tok"), \
                 mock.patch.object(lifecycle, "DriveClient", return_value=fake_allow), \
                 contextlib.redirect_stdout(out):
                rc = lifecycle.main(
                    ["pull", self.EP_ID, "--workdir", str(wdir_allow), "--recursive", "--allow-scripts"]
                )
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["rejected"], [])
            got = sorted(Path(p).name for p in payload["downloadedRawInputs"])
            self.assertEqual(got, ["build.sh", "helper.py", "meta.json", "run.bash"])

    def test_pull_dry_run_and_opt_in_purge(self) -> None:
        fake = _FakeDriveClient(
            {
                self.EP_ID: [
                    {"id": "doc-1", "name": "Script", "mimeType": "application/vnd.google-apps.document"},
                    {"id": "aud-1", "name": "voice.wav", "mimeType": "audio/wav"},
                    {"id": "vid-1", "name": "cam.mp4", "mimeType": "video/mp4"},
                ],
                self.ROOT_ID: [
                    {"id": "legacy-1", "name": "omg_portable_skill_package_v8.zip", "mimeType": "application/zip"},
                ],
            }
        )
        with tempfile.TemporaryDirectory() as td:
            wdir = Path(td) / "work"
            out = io.StringIO()
            with mock.patch.object(lifecycle, "resolve_access_token", return_value="fake-tok"), \
                 mock.patch.object(lifecycle, "DriveClient", return_value=fake), \
                 contextlib.redirect_stdout(out):
                rc = lifecycle.main(["pull", self.EP_ID, "--workdir", str(wdir), "--retro-root", self.ROOT_ID, "--dry-run"])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["dryRun"])
            self.assertEqual(len(payload["wouldDownload"]), 3)
            self.assertEqual(payload["rejected"], [])
            self.assertEqual(payload["purgedDrivePackages"], {"skipped": True})
            self.assertEqual(fake.downloads, [])
            self.assertEqual(fake.exports, [])
            self.assertEqual(fake.trashed, [])
            self.assertFalse(wdir.exists())

            # Opt-in --purge-packages with --dry-run plans purge without mutating Drive.
            out_purge = io.StringIO()
            with mock.patch.object(lifecycle, "resolve_access_token", return_value="fake-tok"), \
                 mock.patch.object(lifecycle, "DriveClient", return_value=fake), \
                 contextlib.redirect_stdout(out_purge):
                rc2 = lifecycle.main(
                    ["pull", self.EP_ID, "--workdir", str(wdir), "--retro-root", self.ROOT_ID, "--purge-packages", "--dry-run"]
                )
            self.assertEqual(rc2, 0)
            payload2 = json.loads(out_purge.getvalue())
            self.assertTrue(payload2["purgedDrivePackages"]["dryRun"])
            self.assertGreaterEqual(payload2["purgedDrivePackages"]["wouldTrashCount"], 1)
            self.assertEqual(fake.trashed, [])


class TestDrivePushSafety(unittest.TestCase):
    EP_ID = "1FakeEpisodeFolder002"

    def test_push_rejects_files_outside_workdir(self) -> None:
        fake = _FakeDriveClient({self.EP_ID: []})
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wdir = root / "work"
            (wdir / "output").mkdir(parents=True)
            outside = root / "outside.mp4"
            outside.write_bytes(b"secret")
            sym = wdir / "output" / "escape.mp4"
            sym.symlink_to(outside)

            with self.assertRaises(ValueError):
                lifecycle.push_draft_episode_workspace(fake, self.EP_ID, wdir, files=[str(outside)], dry_run=True)
            with self.assertRaises(ValueError):
                lifecycle.push_draft_episode_workspace(fake, self.EP_ID, wdir, files=["../outside.mp4"], dry_run=True)
            with self.assertRaises(ValueError):
                lifecycle.push_draft_episode_workspace(fake, self.EP_ID, wdir, files=[str(sym)], dry_run=True)
            with self.assertRaises(ValueError):
                lifecycle.push_draft_episode_workspace(fake, self.EP_ID, wdir, files=["/etc/passwd"], dry_run=True)
            self.assertEqual(fake.uploads, [])

    def test_push_skips_existing_and_dry_run_never_mutates(self) -> None:
        fake = _FakeDriveClient(
            {
                self.EP_ID: [
                    {"id": "ex-1", "name": "already_there.mp4", "mimeType": "video/mp4"},
                ]
            }
        )
        with tempfile.TemporaryDirectory() as td:
            wdir = Path(td) / "work"
            out_dir = wdir / "output"
            out_dir.mkdir(parents=True)
            (out_dir / "already_there.mp4").write_bytes(b"old")
            (out_dir / "new_draft.mp4").write_bytes(b"new")
            (out_dir / "qa.png").write_bytes(b"png")

            # Dry-run via CLI
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with mock.patch.object(lifecycle, "resolve_access_token", return_value="fake-tok"), \
                 mock.patch.object(lifecycle, "DriveClient", return_value=fake), \
                 contextlib.redirect_stdout(out_buf), \
                 contextlib.redirect_stderr(err_buf):
                rc = lifecycle.main(["push", self.EP_ID, "--workdir", str(wdir), "--dry-run"])
            self.assertEqual(rc, 0)
            dry = json.loads(out_buf.getvalue())
            self.assertTrue(dry["dryRun"])
            self.assertTrue(dry["draft"])
            self.assertFalse(dry["folderRenamed"])
            self.assertEqual(dry["wouldUpload"], ["new_draft.mp4", "qa.png"])
            self.assertEqual(dry["skippedExisting"], ["already_there.mp4"])
            self.assertEqual(fake.uploads, [])
            self.assertEqual(fake.renamed, [])
            self.assertEqual(fake.trashed, [])

            # First real push uploads only the two new files.
            err1 = io.StringIO()
            with contextlib.redirect_stderr(err1):
                res1 = lifecycle.push_draft_episode_workspace(fake, self.EP_ID, wdir, dry_run=False)
            self.assertEqual(res1["uploaded"], ["new_draft.mp4", "qa.png"])
            self.assertEqual(res1["skippedExisting"], ["already_there.mp4"])
            self.assertFalse(res1["folderRenamed"])
            self.assertEqual(fake.renamed, [])
            self.assertEqual(fake.trashed, [])

            # Re-run skips everything and does not duplicate uploads.
            uploads_before = len(fake.uploads)
            err2 = io.StringIO()
            with contextlib.redirect_stderr(err2):
                res2 = lifecycle.push_draft_episode_workspace(fake, self.EP_ID, wdir, dry_run=False)
            self.assertEqual(res2["uploaded"], [])
            self.assertEqual(res2["skippedExisting"], ["already_there.mp4", "new_draft.mp4", "qa.png"])
            self.assertEqual(len(fake.uploads), uploads_before)

            # Explicit --file relative to workdir works when inside workdir.
            extra = wdir / "notes.md"
            extra.write_text("draft notes\n", encoding="utf-8")
            res3 = lifecycle.push_draft_episode_workspace(
                fake, self.EP_ID, wdir, files=["notes.md"], dry_run=True
            )
            self.assertEqual(res3["wouldUpload"], ["notes.md"])
            self.assertEqual(res3["skippedExisting"], [])


class TestOwnerAskedGate(unittest.TestCase):
    ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"

    def _run(self, argv: list[str]):
        with mock.patch.object(lifecycle, "resolve_access_token") as tok, \
             mock.patch.object(lifecycle, "DriveClient"), \
             mock.patch.object(lifecycle, "purge_drive_skill_packages", return_value={}) as purge, \
             mock.patch.object(lifecycle, "complete_episode_workspace", return_value={}) as comp, \
             mock.patch.object(lifecycle, "pull_raw_episode_from_drive", return_value={}) as pull, \
             contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            rc = lifecycle.main(argv)
        return rc, tok, purge, comp, pull

    def test_real_complete_refused_without_owner_asked(self) -> None:
        rc, tok, _, comp, _ = self._run(["complete", self.ID, "--workdir", "w"])
        self.assertEqual(rc, 2)
        tok.assert_not_called()
        comp.assert_not_called()

    def test_real_purge_packages_refused_without_owner_asked(self) -> None:
        rc, tok, purge, _, _ = self._run(["purge-packages"])
        self.assertEqual(rc, 2)
        tok.assert_not_called()
        purge.assert_not_called()

    def test_pull_with_purge_refused_without_owner_asked(self) -> None:
        rc, tok, _, _, pull = self._run(["pull", self.ID, "--purge-packages"])
        self.assertEqual(rc, 2)
        tok.assert_not_called()
        pull.assert_not_called()

    def test_dry_run_and_plain_pull_need_no_flag(self) -> None:
        for argv in (["complete", self.ID, "--workdir", "w", "--dry-run"], ["purge-packages", "--dry-run"],
                     ["pull", self.ID, "--purge-packages", "--dry-run"], ["pull", self.ID]):
            rc, tok, _, _, _ = self._run(argv)
            self.assertEqual(rc, 0, argv)
            tok.assert_called_once()

    def test_owner_asked_lets_each_write_run(self) -> None:
        rc, _, _, comp, _ = self._run(["complete", self.ID, "--workdir", "w", "--owner-asked"])
        self.assertEqual((rc, comp.call_count), (0, 1))
        rc, _, purge, _, _ = self._run(["purge-packages", "--owner-asked"])
        self.assertEqual((rc, purge.call_count), (0, 1))
        rc, _, _, _, pull = self._run(["pull", self.ID, "--purge-packages", "--owner-asked"])
        self.assertEqual((rc, pull.call_count), (0, 1))

    def test_default_pull_workdir_is_under_home_ai_not_tmp(self) -> None:
        _, _, _, _, pull = self._run(["pull", self.ID])
        wdir = Path(pull.call_args.args[2]).resolve()
        self.assertTrue(wdir.is_relative_to((Path.home() / "ai").resolve()), wdir)

    def test_double_dot_inside_a_name_is_allowed_but_dot_tokens_are_not(self) -> None:
        self.assertIsNone(lifecycle.validate_drive_name("take..final.mp4"))
        for bad in ("..", ".", "a/b", "a\\b", "/abs.wav"):
            self.assertIsNotNone(lifecycle.validate_drive_name(bad), bad)


class TestDriveDocsMatchCode(unittest.TestCase):
    def test_real_push_refused_without_owner_asked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wdir = Path(td)
            (wdir / "final.mp4").write_bytes(b"x")
            with mock.patch.object(lifecycle, "resolve_access_token") as tok, mock.patch.object(lifecycle, "push_draft_episode_workspace") as push, contextlib.redirect_stderr(io.StringIO()):
                rc = lifecycle.main(["push", "1AbCdEfGhIjKlMnOpQrStUvWxYz012345", "--workdir", str(wdir)])
            self.assertEqual(rc, 2)
            tok.assert_not_called()
            push.assert_not_called()

    def test_docs_reflect_opt_in_purge_and_explicit_ask_push(self) -> None:
        ref_doc = (overlay_path("skills/omg-shorts/references/cloud-drive-lifecycle.md")).read_text(encoding="utf-8")
        skill_doc = (overlay_path("skills/omg-shorts/SKILL.md")).read_text(encoding="utf-8")
        for label, txt in (("cloud-drive-lifecycle.md", ref_doc), ("SKILL.md", skill_doc)):
            self.assertIn("--purge-packages", txt, label)
            self.assertIn("read-only by default", txt.lower(), label)
            self.assertIn("push", txt, label)
            self.assertIn("explicit ask", txt.lower(), label)
            self.assertIn("(Done) ", txt, label)
            self.assertNotIn("also auto-purges", txt, label)
            self.assertNotIn("and auto-purges", txt, label)
        self.assertNotIn("\u2014", ref_doc)

    def test_docs_write_examples_carry_owner_asked(self) -> None:
        """Every copy-paste Drive-writing example in both docs must include --owner-asked (else it exits 2)."""
        import re
        bt = chr(96)
        spans = 0
        for rel in ("skills/omg-shorts/references/cloud-drive-lifecycle.md", "skills/omg-shorts/SKILL.md"):
            txt = overlay_path(rel).read_text(encoding="utf-8")
            for span in re.findall(bt + "([^" + bt + "]*gdrive_episode_lifecycle" + r"\.py [^" + bt + "]*)" + bt, txt):
                writes = re.search(r"lifecycle\.py (push|complete|purge-packages)\b", span) or (
                    re.search(r"lifecycle\.py pull\b", span) and "--purge-packages" in span)
                if writes:
                    spans += 1
                    self.assertIn("--owner-asked", span, f"{rel}: {span}")
        self.assertGreaterEqual(spans, 4)


class TestDoctorExtraFframes(unittest.TestCase):
    def _run_check(self, profile: str, *, env: dict[str, str], cargo_path: str | None) -> list[dict[str, str]]:
        doctor.ROWS.clear()
        with mock.patch.dict(os.environ, env, clear=False):
            if "FFRAMES_HOME" not in env:
                os.environ.pop("FFRAMES_HOME", None)
            with mock.patch.object(doctor.shutil, "which", return_value=cargo_path), \
                 mock.patch.object(doctor, "run", return_value=(0, "cargo 1.85.0")):
                doctor.check_optional_studio_tools(profile)
        return list(doctor.ROWS)

    def test_cargo_only_is_warn_not_built(self) -> None:
        rows = self._run_check("extras", env={}, cargo_path="/usr/bin/cargo")
        ff = [r for r in rows if r["check"] == "extra:fframes"]
        self.assertEqual(len(ff), 1)
        self.assertEqual(ff[0]["status"], "WARN")
        self.assertIn("cargo present, fframes not built", ff[0]["detail"])

    def test_empty_fframes_home_is_still_warn(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rows = self._run_check("all", env={"FFRAMES_HOME": td}, cargo_path="/usr/bin/cargo")
            ff = [r for r in rows if r["check"] == "extra:fframes"]
            self.assertEqual(len(ff), 1)
            self.assertEqual(ff[0]["status"], "WARN")
            self.assertIn("cargo present, fframes not built", ff[0]["detail"])

            rows_no_cargo = self._run_check("extras", env={"FFRAMES_HOME": td}, cargo_path=None)
            ff2 = [r for r in rows_no_cargo if r["check"] == "extra:fframes"]
            self.assertEqual(len(ff2), 1)
            self.assertEqual(ff2[0]["status"], "WARN")

    def test_fframes_home_with_build_is_pass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rel = Path(td) / "target" / "release"
            rel.mkdir(parents=True)
            bin_path = rel / "anime_pkg"
            bin_path.write_bytes(b"elf")
            os.chmod(bin_path, stat.S_IRWXU)
            rows = self._run_check("extras", env={"FFRAMES_HOME": td}, cargo_path="/usr/bin/cargo")
            ff = [r for r in rows if r["check"] == "extra:fframes"]
            self.assertEqual(len(ff), 1)
            self.assertEqual(ff[0]["status"], "PASS")

    def test_never_runs_in_minimal_or_light(self) -> None:
        rows_min = self._run_check("minimal", env={}, cargo_path="/usr/bin/cargo")
        self.assertEqual(rows_min, [])

        for prof in ("minimal", "extras", "all"):
            r = subprocess.run(
                [sys.executable, "scripts/setup/doctor.py", "--profile", prof, "--light", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            parsed = json.loads(r.stdout[: r.stdout.rindex("]") + 1])
            checks = {x["check"] for x in parsed}
            self.assertNotIn("extra:fframes", checks, prof)
            self.assertNotIn("extra:resemble-perth", checks, prof)


class TestDriveTraceLogsAndIdempotentDonePrefix(unittest.TestCase):
    EP_ID = "1FakeEpisodeFolder003"

    def test_trace_logs_telemetry_matching_and_overwrite_on_iteration(self) -> None:
        for suf in (".log", ".jsonl", ".trace.json", ".trace.log", ".debug_report.json", ".debug_report.md", ".telemetry.json", ".qa.txt"):
            self.assertTrue(
                lifecycle.is_telemetry_or_qa_artifact_name(f"episode_run{suf}"),
                f"Expected telemetry match for {suf}",
            )
        self.assertIn(".log", lifecycle.DRAFT_PUSH_SUFFIXES)
        self.assertIn(".jsonl", lifecycle.DRAFT_PUSH_SUFFIXES)
        self.assertIn(".log", lifecycle.COMPLETE_UPLOAD_SUFFIXES)
        self.assertIn(".jsonl", lifecycle.COMPLETE_UPLOAD_SUFFIXES)

        fake = _FakeDriveClient({
            self.EP_ID: [
                {"id": "raw-1", "name": "raw_take.mp4", "mimeType": "video/mp4"},
                {"id": "old-mp4", "name": "retro - Test Short (v1 final).mp4", "mimeType": "video/mp4"},
                {"id": "old-log", "name": "render.log", "mimeType": "text/plain"},
                {"id": "old-jsonl", "name": "events.jsonl", "mimeType": "application/json"},
                {"id": "old-trace", "name": "run.trace.json", "mimeType": "application/json"},
            ]
        })
        with tempfile.TemporaryDirectory() as td:
            wdir = Path(td) / "ep_work"
            out_dir = wdir / "output"
            logs_dir = wdir / "logs"
            out_dir.mkdir(parents=True)
            logs_dir.mkdir(parents=True)
            (out_dir / "retro - Test Short (v1 final).mp4").write_bytes(b"mp4-v2")
            (out_dir / "raw_leak.mp4").write_bytes(b"raw")
            (out_dir / "render.log").write_text("iter 2 log\n", encoding="utf-8")
            (logs_dir / "events.jsonl").write_text('{"iter": 2}\n', encoding="utf-8")
            (logs_dir / "run.trace.json").write_text('{"iter": 2}\n', encoding="utf-8")
            (logs_dir / "detail.trace.log").write_text("trace line 2\n", encoding="utf-8")

            with contextlib.redirect_stderr(io.StringIO()):
                res_push = lifecycle.push_draft_episode_workspace(
                    fake, self.EP_ID, wdir, overwrite_telemetry=True, dry_run=False
                )
            uploaded_set = set(res_push["uploaded"])
            self.assertEqual(uploaded_set, {"render.log", "events.jsonl", "run.trace.json", "detail.trace.log"})
            self.assertEqual(res_push["skippedExisting"], ["retro - Test Short (v1 final).mp4"])
            self.assertNotIn("raw_leak.mp4", uploaded_set)

            # complete_episode_workspace uploads/updates deliverables + all trace logs and prefixes (Done)
            fake.uploads.clear()
            comp_res = lifecycle.complete_episode_workspace(fake, self.EP_ID, wdir, dry_run=False)
            comp_uploaded = set(comp_res["uploaded"])
            self.assertIn("retro - Test Short (v1 final).mp4", comp_uploaded)
            self.assertIn("render.log", comp_uploaded)
            self.assertIn("events.jsonl", comp_uploaded)
            self.assertIn("run.trace.json", comp_uploaded)
            self.assertIn("detail.trace.log", comp_uploaded)
            self.assertNotIn("raw_leak.mp4", comp_uploaded)
            self.assertEqual(fake.renamed, [(self.EP_ID, "(Done) ")])

    def test_idempotent_done_prefix_and_standing_rules_in_docs(self) -> None:
        client = lifecycle.DriveClient("tok")
        with mock.patch.object(client, "get_meta", return_value={"id": "F1", "name": "(Done) Episode 1"}), \
             mock.patch.object(client, "_json_req") as req_mock:
            res = client.prefix_folder_name("F1", prefix="(Done) ")
        self.assertFalse(res["changed"])
        self.assertEqual(res["name"], "(Done) Episode 1")
        req_mock.assert_not_called()

        with mock.patch.object(client, "get_meta", return_value={"id": "F1", "name": "Episode 1"}), \
             mock.patch.object(client, "_json_req", return_value={"id": "F1", "name": "(Done) Episode 1"}) as req_mock:
            res2 = client.prefix_folder_name("F1", prefix="(Done) ")
        self.assertTrue(res2["changed"])
        self.assertEqual(res2["name"], "(Done) Episode 1")
        req_mock.assert_called_once()

        deliv_doc = (REPO_ROOT / "skills/video-delivery-drive-and-publish/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("(Done) ", deliv_doc)
        self.assertIn("debug trace logs", deliv_doc.lower())
        self.assertIn("immediately", deliv_doc.lower())

        omg_doc = (overlay_path("skills/omg-shorts/SKILL.md")).read_text(encoding="utf-8")
        self.assertIn("debug trace logs", omg_doc.lower())
        self.assertIn("immediately", omg_doc.lower())


if __name__ == "__main__":
    unittest.main()
