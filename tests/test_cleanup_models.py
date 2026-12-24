"""Unit tests for scripts/setup/cleanup_models.py (temp dirs only, zero network)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "setup"))
import cleanup_models  # noqa: E402


def _write_bytes(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


class CleanupModelsTest(unittest.TestCase):
    def _make_lock(self, root: Path) -> Path:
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
            ],
            "binaries": [],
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
            root = Path(td)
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
            root = Path(td)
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
            root = Path(td)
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

    def test_apply_prune_hf_cache_keeps_pinned_snapshot_and_blob(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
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

            kept_snap = hub / "models--org--min-model/snapshots/rev_pinned_1"
            stale_snap = hub / "models--org--min-model/snapshots/rev_old_0"
            kept_snap.mkdir(parents=True)
            (kept_snap / "model.bin").symlink_to(kept_blob)
            _write_bytes(stale_snap / "model.bin", 12)

            other_repo = hub / "models--someone--other"
            _write_bytes(other_repo / "snapshots/abc/file.bin", 40)

            rep = cleanup_models.run_cleanup(
                profile="minimal", apply=True, prune_unlocked=False, prune_hf_cache=True, lock_path=lp, env=env
            )
            self.assertTrue(kept_blob.exists())
            self.assertTrue((kept_snap / "model.bin").is_symlink())
            self.assertFalse(stale_snap.exists())
            self.assertFalse(other_repo.exists())
            self.assertFalse(orphan_blob.exists())
            self.assertFalse(incomplete_blob.exists())
            self.assertEqual(rep["deleted_bytes"], 12 + 40 + 25 + 8)

    def test_symlink_safety_never_deletes_external_target(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lp = self._make_lock(root)
            env = self._env(root)
            external_dir = root / "external-llm/qwen4"
            external_file = external_dir / "model.gguf"
            _write_bytes(external_file, 50)
            (root / "models").mkdir(parents=True)
            bad_link = root / "models/external-link"
            bad_link.symlink_to(external_dir)

            cleanup_models.run_cleanup(profile="minimal", apply=True, lock_path=lp, env=env)
            self.assertFalse(bad_link.exists())
            self.assertFalse(bad_link.is_symlink())
            self.assertTrue(external_file.exists())

    def test_symlinked_locked_file_and_verified_sidecar_are_kept(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lp = self._make_lock(root)
            env = self._env(root)
            blob = root / "hf/hub/blobs/ab/abcdef"
            _write_bytes(blob, 10)
            kept_snap = root / "hf/hub/models--org--min-model/snapshots/rev_pinned_1"
            kept_snap.mkdir(parents=True)
            (kept_snap / "model.bin").symlink_to(blob)
            model_dir = root / "models/hf/org--min-model"
            model_dir.mkdir(parents=True)
            model_link = model_dir / "model.bin"
            model_link.symlink_to(blob)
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


if __name__ == "__main__":
    unittest.main()
