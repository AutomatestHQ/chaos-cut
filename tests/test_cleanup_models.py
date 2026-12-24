"""Unit tests for scripts/setup/cleanup_models.py (temp dirs only, zero network)."""
import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "setup"))
import cleanup_models  # noqa: E402


def _write_bytes(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def _symlink_or_skip(test_case: unittest.TestCase, link: Path, target: Path, target_is_directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except OSError as exc:
        test_case.skipTest(f"symlinks unavailable in this environment: {exc}")


class CleanupModelsTest(unittest.TestCase):
    def _make_lock(self, root: Path, extra_models=None, extra_binaries=None) -> Path:
        lock = {
            "schema": "vp-models-lock/v1",
            "models": [
                {
                    "id": "min-hf",
                    "kind": "hf",
                    "repo": "org/min-model",
                    "revision": "rev_pinned_1",
                    "profiles": ["minimal", "gpu"],
                    "hf_cache": True,
                    "target_dir": "${VP_MODELS_DIR}/hf/org--min-model",
                    "files": [{"path": "model.bin", "size": 10}],
                },
                {
                    "id": "extra-model",
                    "kind": "url",
                    "profiles": ["extras"],
                    "target_dir": "${VP_MODELS_DIR}/extras-mod",
                    "files": [{"path": "extra.bin", "size": 20}],
                },
                *(extra_models or []),
            ],
            "binaries": list(extra_binaries or []),
            "fonts": [],
        }
        lp = root / "models.lock.json"
        lp.write_text(json.dumps(lock), encoding="utf-8")
        return lp

    def _env(self, root: Path) -> dict[str, str]:
        return {
            "VP_MODELS_DIR": str(root / "models"),
            "VP_TOOLS_DIR": str(root / "tools"),
            "VP_FONTS_DIR": str(root / "fonts"),
            "VP_BIN_DIR": str(root / "bin"),
            "TORCH_HOME": str(root / "torch"),
            "HF_HOME": str(root / "hf"),
        }

    def test_dry_run_deletes_nothing_and_reports_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)
            env = self._env(root)
            kept = root / "models/hf/org--min-model/model.bin"
            part = root / "models/hf/org--min-model/model.bin.part"
            stale = root / "models/old-junk/weights.bin"
            _write_bytes(kept, 10)
            _write_bytes(part, 7)
            _write_bytes(stale, 30)

            rep = cleanup_models.run_cleanup(profile="minimal", apply=False, lock_path=lp, env=env)
            self.assertEqual(rep["mode"], "dry-run")
            self.assertEqual(rep["kept_files"], 1)
            self.assertEqual(rep["kept_bytes"], 10)
            self.assertEqual(rep["reclaimable_bytes"], 37)
            self.assertTrue(kept.exists())
            self.assertTrue(part.exists())
            self.assertTrue(stale.exists())

    def test_apply_clean_partials_preserves_locked(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)
            env = self._env(root)
            kept = root / "models/hf/org--min-model/model.bin"
            part = root / "models/hf/org--min-model/foo.part"
            tmp = root / "models/hf/org--min-model/bar.tmp"
            _write_bytes(kept, 10)
            _write_bytes(part, 5)
            _write_bytes(tmp, 6)

            rep = cleanup_models.run_cleanup(
                profile="minimal", apply=True, clean_partials=True, prune_unlocked=False, lock_path=lp, env=env
            )
            self.assertEqual(rep["deleted_count"], 2)
            self.assertEqual(rep["deleted_bytes"], 11)
            self.assertTrue(kept.exists())
            self.assertFalse(part.exists())
            self.assertFalse(tmp.exists())

    def test_apply_prune_unlocked_leaves_bin_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)
            env = self._env(root)
            kept = root / "models/hf/org--min-model/model.bin"
            extra = root / "models/extras-mod/extra.bin"
            user_bin = root / "bin/my-personal-tool"
            _write_bytes(kept, 10)
            _write_bytes(extra, 20)
            _write_bytes(user_bin, 99)

            rep = cleanup_models.run_cleanup(profile="minimal", apply=True, lock_path=lp, env=env)
            self.assertEqual(rep["deleted_bytes"], 20)
            self.assertTrue(kept.exists())
            self.assertFalse(extra.exists())
            self.assertFalse((root / "models/extras-mod").exists())
            self.assertTrue(user_bin.exists())

    def test_apply_prune_hf_cache_keeps_pinned_snapshot_blob_and_empty_hf_subdirs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)
            env = self._env(root)
            hub = root / "hf/hub"
            shared_blobs = hub / "blobs"
            kept_blob = shared_blobs / "blob_kept"
            orphan_blob = shared_blobs / "blob_orphan"
            incomplete_blob = shared_blobs / "blob_wip.incomplete"
            _write_bytes(kept_blob, 15)
            _write_bytes(orphan_blob, 25)
            _write_bytes(incomplete_blob, 8)

            kept_repo = hub / "models--org--min-model"
            kept_snap = kept_repo / "snapshots/rev_pinned_1"
            stale_snap = kept_repo / "snapshots/rev_old_0"
            kept_refs = kept_repo / "refs"
            kept_repo_blobs = kept_repo / "blobs"
            kept_snap.mkdir(parents=True)
            kept_refs.mkdir(parents=True)
            kept_repo_blobs.mkdir(parents=True)
            _symlink_or_skip(self, kept_snap / "model.bin", kept_blob)
            _write_bytes(stale_snap / "model.bin", 12)

            other_repo = hub / "models--someone--other"
            _write_bytes(other_repo / "snapshots/abc/file.bin", 40)

            rep = cleanup_models.run_cleanup(
                profile="minimal", apply=True, prune_unlocked=False, prune_hf_cache=True, lock_path=lp, env=env
            )
            self.assertTrue(kept_blob.exists())
            self.assertTrue((kept_snap / "model.bin").is_symlink())
            self.assertTrue(kept_refs.is_dir())
            self.assertTrue(kept_repo_blobs.is_dir())
            self.assertTrue((kept_repo / "snapshots").is_dir())
            self.assertFalse(stale_snap.exists())
            self.assertFalse(other_repo.exists())
            self.assertFalse(orphan_blob.exists())
            self.assertFalse(incomplete_blob.exists())
            self.assertEqual(rep["deleted_bytes"], 12 + 40 + 25 + 8)

    def test_symlink_safety_never_deletes_external_target(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)
            env = self._env(root)
            external_dir = root / "external-llm/qwen4"
            external_file = external_dir / "model.gguf"
            _write_bytes(external_file, 50)
            (root / "models").mkdir(parents=True)
            bad_link = root / "models/external-link"
            _symlink_or_skip(self, bad_link, external_dir, target_is_directory=True)

            cleanup_models.run_cleanup(profile="minimal", apply=True, lock_path=lp, env=env)
            self.assertFalse(bad_link.exists())
            self.assertFalse(bad_link.is_symlink())
            self.assertTrue(external_file.exists())

    def test_symlinked_locked_file_and_verified_sidecar_are_kept(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)
            env = self._env(root)
            blob = root / "hf/hub/blobs/ab/abcdef"
            _write_bytes(blob, 10)
            kept_snap = root / "hf/hub/models--org--min-model/snapshots/rev_pinned_1"
            kept_snap.mkdir(parents=True)
            _symlink_or_skip(self, kept_snap / "model.bin", blob)
            model_dir = root / "models/hf/org--min-model"
            model_dir.mkdir(parents=True)
            model_link = model_dir / "model.bin"
            _symlink_or_skip(self, model_link, blob)
            sidecar = model_dir / "model.bin.verified"
            _write_bytes(sidecar, 12)
            _write_bytes(root / "hf/hub/blobs/.huggingface-shared-blobs", 2)
            _write_bytes(root / "fonts/.uuid", 36)

            rep = cleanup_models.run_cleanup(profile="minimal", apply=True, prune_hf_cache=True, lock_path=lp, env=env)
            self.assertEqual(rep["deleted_count"], 0)
            self.assertTrue(model_link.is_symlink())
            self.assertTrue(sidecar.exists())
            self.assertTrue(blob.exists())
            self.assertTrue((root / "hf/hub/blobs/.huggingface-shared-blobs").exists())
            self.assertTrue((root / "fonts/.uuid").exists())

    # (a) .. traversal & out-of-root rejection in _delete_item and _is_within
    def test_delete_item_rejects_traversal_and_out_of_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            managed = root / "models"
            sub = managed / "sub"
            sub.mkdir(parents=True)
            outside = root / "outside.txt"
            _write_bytes(outside, 16)

            self.assertFalse(cleanup_models._is_within(managed / "sub/../../outside.txt", managed))
            self.assertFalse(cleanup_models._is_within(outside, managed))

            bad_cases = [
                {"path": str(managed / "sub/../../outside.txt"), "root": str(managed), "bytes": 16},
                {"path": str(managed / ".."), "root": str(managed), "bytes": 0},
                {"path": str(managed), "root": str(managed), "bytes": 0},
                {"path": str(outside), "root": str(managed), "bytes": 16},
                {"path": "", "root": str(managed), "bytes": 0},
                {"path": ".", "root": str(managed), "bytes": 0},
            ]
            for item in bad_cases:
                with self.assertRaises(RuntimeError, msg=f"failed to reject {item['path']!r}"):
                    cleanup_models._delete_item(item)
            self.assertTrue(outside.exists())

            # Missing path inside root returns (False, 0) without error.
            removed, nbytes = cleanup_models._delete_item(
                {"path": str(managed / "sub/missing.bin"), "root": str(managed), "bytes": 99}
            )
            self.assertFalse(removed)
            self.assertEqual(nbytes, 0)

    def test_delete_item_handles_readonly_tree(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            managed = root / "models"
            ro_dir = managed / "ro-junk"
            ro_file = ro_dir / "locked.bin"
            _write_bytes(ro_file, 14)
            os.chmod(ro_file, stat.S_IREAD)
            try:
                removed, nbytes = cleanup_models._delete_item(
                    {"path": str(ro_dir), "root": str(managed), "bytes": 14}
                )
                self.assertTrue(removed)
                self.assertEqual(nbytes, 14)
                self.assertFalse(ro_dir.exists())
            finally:
                if ro_file.exists():
                    os.chmod(ro_file, 0o600)

    # (b) symlinked managed root, symlinked HF_HOME/hub, symlinked allowed models--* dir
    def test_symlinked_managed_root_hf_hub_and_allowed_repo_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)

            # 1. Symlinked managed root + symlinked ancestor of managed root
            ext_models = root / "external-models"
            ext_weight = ext_models / "keep-me.gguf"
            _write_bytes(ext_weight, 44)
            sym_models = root / "models-link"
            _symlink_or_skip(self, sym_models, ext_models, target_is_directory=True)

            ext_tools_parent = root / "external-tools-parent"
            ext_tool_file = ext_tools_parent / "tools/keep-tool.bin"
            _write_bytes(ext_tool_file, 33)
            sym_tools_parent = root / "tools-parent-link"
            _symlink_or_skip(self, sym_tools_parent, ext_tools_parent, target_is_directory=True)

            # 2. Symlinked HF_HOME/hub
            ext_hub = root / "external-hf-hub"
            ext_hub_repo = ext_hub / "models--other--do-not-touch/snapshots/a/w.bin"
            _write_bytes(ext_hub_repo, 55)
            hf_home = root / "hf"
            hf_home.mkdir()
            _symlink_or_skip(self, hf_home / "hub", ext_hub, target_is_directory=True)

            env = {
                "VP_MODELS_DIR": str(sym_models),
                "VP_TOOLS_DIR": str(sym_tools_parent / "tools"),
                "VP_FONTS_DIR": str(root / "fonts"),
                "VP_BIN_DIR": str(root / "bin"),
                "TORCH_HOME": str(root / "torch"),
                "HF_HOME": str(hf_home),
            }
            rep = cleanup_models.run_cleanup(profile="minimal", apply=True, prune_hf_cache=True, lock_path=lp, env=env)
            self.assertEqual(rep["deleted_count"], 0)
            self.assertTrue(ext_weight.exists())
            self.assertTrue(ext_tool_file.exists())
            self.assertTrue(ext_hub_repo.exists())

            # 3. Real HF_HOME/hub with symlinked allowed models--org--min-model dir
            real_hf = root / "real-hf"
            real_hub = real_hf / "hub"
            real_hub.mkdir(parents=True)
            ext_allowed_repo = root / "external-allowed-repo"
            ext_stale_snap = ext_allowed_repo / "snapshots/old_rev/file.bin"
            _write_bytes(ext_stale_snap, 22)
            _symlink_or_skip(self, real_hub / "models--org--min-model", ext_allowed_repo, target_is_directory=True)
            # Shared blob must also be retained fail-closed because allowed repo is symlinked/uncertain.
            shared_blob = real_hub / "blobs/maybe_used_blob"
            _write_bytes(shared_blob, 19)

            env2 = dict(self._env(root), HF_HOME=str(real_hf))
            rep2 = cleanup_models.run_cleanup(profile="minimal", apply=True, prune_hf_cache=True, lock_path=lp, env=env2)
            self.assertEqual(rep2["deleted_count"], 0)
            self.assertTrue(ext_stale_snap.exists())
            self.assertTrue(shared_blob.exists())

    # (c) unsafe root rejection (REPO, $HOME, /, ancestor of VP_BIN_DIR)
    def test_unsafe_roots_are_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)
            fake_home = root / "fake-home"
            fake_home.mkdir()
            base_env = dict(self._env(root), HOME=str(fake_home))

            unsafe_values = [
                "/",
                str(fake_home),
                str(Path.home()),
                str(REPO),
                str(REPO / "scripts"),
                str(REPO.parent),
                str(root),  # ancestor of VP_BIN_DIR (root / "bin")
                str(root / "bin"),  # equal to VP_BIN_DIR
            ]
            for bad in unsafe_values:
                env = dict(base_env, VP_MODELS_DIR=bad)
                with self.assertRaises(ValueError, msg=f"expected unsafe root rejection for {bad!r}"):
                    cleanup_models.run_cleanup(profile="minimal", apply=False, lock_path=lp, env=env)

    # (d) CLI main() + --json + error handling
    def test_cli_main_json_success_and_errors(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)
            env = self._env(root)
            _write_bytes(root / "models/old/junk.bin", 12)

            with mock.patch.dict(os.environ, env, clear=False):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cleanup_models.main(["--profile", "minimal", "--lock", str(lp), "--json"])
                self.assertEqual(rc, 0)
                data = json.loads(buf.getvalue())
                self.assertEqual(data["mode"], "dry-run")
                self.assertEqual(data["reclaimable_bytes"], 12)

            # Unsafe root under --json returns exit 2 and valid JSON error (no traceback)
            bad_env = dict(env, VP_MODELS_DIR="/")
            with mock.patch.dict(os.environ, bad_env, clear=False):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cleanup_models.main(["--profile", "minimal", "--lock", str(lp), "--json"])
                self.assertEqual(rc, 2)
                err = json.loads(buf.getvalue())
                self.assertEqual(err["error_type"], "ValueError")
                self.assertIn("refusing unsafe managed root", err["error"])

            # Invalid CLI flag under --json returns exit 2 and valid JSON error
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cleanup_models.main(["--profile", "no-such-profile", "--json"])
            self.assertEqual(rc, 2)
            err = json.loads(buf.getvalue())
            self.assertEqual(err["error_type"], "ArgumentError")

            # Missing lock file under --json returns exit 1 and valid JSON error
            with mock.patch.dict(os.environ, env, clear=False):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cleanup_models.main(["--profile", "minimal", "--lock", str(root / "missing.json"), "--json"])
                self.assertEqual(rc, 1)
                err = json.loads(buf.getvalue())
                self.assertEqual(err["error_type"], "FileNotFoundError")

    # (e) all-missing-dirs with prune_hf_cache=True
    def test_all_missing_dirs_with_prune_hf_cache(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)
            env = self._env(root)
            for apply_flag in (False, True):
                rep = cleanup_models.run_cleanup(
                    profile="minimal", apply=apply_flag, prune_hf_cache=True, lock_path=lp, env=env
                )
                self.assertEqual(rep["kept_files"], 0)
                self.assertEqual(rep["items"], [])
                self.assertEqual(rep["deleted_count"], 0)
                self.assertEqual(rep["deleted_bytes"], 0)

    # (f) unpacked archive dir retention (DeepFilterNet3 / rhubarb-1.14.0 / unzip flag)
    def test_unpacked_archive_dirs_are_retained(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(
                root,
                extra_models=[
                    {
                        "id": "deepfilternet3-ckpt",
                        "kind": "url",
                        "profiles": ["gpu"],
                        "target_dir": "${VP_MODELS_DIR}/DeepFilterNet3",
                        "unzip": True,
                        "files": [{"path": "DeepFilterNet3.zip", "size": 10}],
                    },
                    {
                        "id": "custom-unzip-no-suffix",
                        "kind": "url",
                        "profiles": ["gpu"],
                        "target_dir": "${VP_MODELS_DIR}/custom-unpacked",
                        "unzip": True,
                        "files": [{"path": "payload.bundle", "size": 10}],
                    },
                ],
                extra_binaries=[
                    {
                        "id": "rhubarb-lip-sync",
                        "kind": "url",
                        "profiles": ["extras"],
                        "target_dir": "${VP_TOOLS_DIR}/rhubarb-1.14.0",
                        "unzip": True,
                        "bin": "Rhubarb-Lip-Sync-1.14.0-Linux/rhubarb",
                        "files": [{"path": "Rhubarb-Lip-Sync-1.14.0-Linux.zip", "size": 10}],
                    }
                ],
            )
            env = self._env(root)
            dfn_ckpt = root / "models/DeepFilterNet3/DeepFilterNet3/checkpoints/model_120.ckpt.best"
            dfn_part = root / "models/DeepFilterNet3/DeepFilterNet3.zip.part"
            custom_unpacked = root / "models/custom-unpacked/nested/weights.bin"
            rhubarb_bin = root / "tools/rhubarb-1.14.0/Rhubarb-Lip-Sync-1.14.0-Linux/rhubarb"
            rhubarb_res = root / "tools/rhubarb-1.14.0/Rhubarb-Lip-Sync-1.14.0-Linux/res/sphinx/model"
            _write_bytes(dfn_ckpt, 50)
            _write_bytes(dfn_part, 7)
            _write_bytes(custom_unpacked, 25)
            _write_bytes(rhubarb_bin, 40)
            _write_bytes(rhubarb_res, 15)

            rep = cleanup_models.run_cleanup(profile="all", apply=True, lock_path=lp, env=env)
            self.assertEqual(rep["deleted_count"], 1)
            self.assertEqual(rep["deleted_bytes"], 7)
            self.assertFalse(dfn_part.exists())
            self.assertTrue(dfn_ckpt.exists())
            self.assertTrue(custom_unpacked.exists())
            self.assertTrue(rhubarb_bin.exists())
            self.assertTrue(rhubarb_res.exists())

    # (g) shared blobs retention when referenced by datasets--* / spaces--* or kept VP_MODELS_DIR symlink
    def test_shared_blobs_retained_for_datasets_spaces_and_vp_models_symlinks(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            lp = self._make_lock(root)
            env = self._env(root)
            hub = root / "hf/hub"
            shared_blobs = hub / "blobs"
            blob_ds = shared_blobs / "blob_from_dataset"
            blob_sp = shared_blobs / "blob_from_space"
            blob_vp = shared_blobs / "blob_from_vp_models"
            blob_orphan = shared_blobs / "blob_truly_orphan"
            _write_bytes(blob_ds, 11)
            _write_bytes(blob_sp, 13)
            _write_bytes(blob_vp, 17)
            _write_bytes(blob_orphan, 29)

            ds_snap = hub / "datasets--org--corpus/snapshots/ds_rev_1"
            ds_snap.mkdir(parents=True)
            _symlink_or_skip(self, ds_snap / "data.parquet", blob_ds)

            sp_snap = hub / "spaces--org--demo/snapshots/sp_rev_1"
            sp_snap.mkdir(parents=True)
            _symlink_or_skip(self, sp_snap / "app.bin", blob_sp)

            # Locked file in VP_MODELS_DIR pointing directly to a shared HF blob (even with no HF snapshot dir)
            vp_dir = root / "models/hf/org--min-model"
            vp_dir.mkdir(parents=True)
            _symlink_or_skip(self, vp_dir / "model.bin", blob_vp)

            rep = cleanup_models.run_cleanup(
                profile="minimal", apply=True, prune_hf_cache=True, lock_path=lp, env=env
            )
            self.assertTrue(blob_ds.exists())
            self.assertTrue(blob_sp.exists())
            self.assertTrue(blob_vp.exists())
            self.assertFalse(blob_orphan.exists())
            self.assertEqual(rep["deleted_count"], 1)
            self.assertEqual(rep["deleted_bytes"], 29)


if __name__ == "__main__":
    unittest.main()
