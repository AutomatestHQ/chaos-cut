#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for Linux Mint GPU workstation bootstrap, uv-pip fallback, and pre-flight specs."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import subprocess
import tarfile
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP_SH = REPO_ROOT / "shared" / "scripts" / "00_bootstrap_workstation_linux_mint.sh"
PATCH_SH = REPO_ROOT / "shared" / "scripts" / "patch_ditto_liveportrait_mediapipe.sh"


class TestWorkstationBootstrapAndSpecs(unittest.TestCase):
    def test_bootstrap_and_patch_scripts_parse_with_bash_n(self) -> None:
        for script in (BOOTSTRAP_SH, PATCH_SH):
            subprocess.run(["bash", "-n", str(script)], check=True)

    def test_bootstrap_dry_run_and_invalid_flag(self) -> None:
        ok = subprocess.run(
            ["bash", str(BOOTSTRAP_SH), "--dry-run", "--python", "3.12"],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("[dry-run] Verified SPDX firewall", ok.stdout)

        bad = subprocess.run(
            ["bash", str(BOOTSTRAP_SH), "--unknown-flag"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(bad.returncode, 2)

    def test_patch_script_falls_back_to_uv_pip_and_respects_keep_nc_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            fake_home = tpath / "home"
            fake_bin = tpath / "bin"
            venv_dir = tpath / "venv"
            purelib = tpath / "site-packages"
            mp_dir = tpath / "mp_models"
            nc_dir = fake_home / ".insightface" / "models" / "buffalo_l"
            uv_log = tpath / "uv_calls.log"

            for d in (fake_bin, venv_dir / "bin", purelib, mp_dir, nc_dir):
                d.mkdir(parents=True)
            (mp_dir / "face_landmarker.task").write_bytes(b"stub-model")

            # Fake venv python: rejects `-m pip --version` (simulating unseeded uv venv), returns purelib for sysconfig.
            fake_py = venv_dir / "bin" / "python"
            fake_py.write_text(
                "#!/usr/bin/env bash\n"
                "if [[ \"$1\" == \"-m\" && \"$2\" == \"pip\" ]]; then exit 1; fi\n"
                f"echo '{purelib}'\n",
                encoding="utf-8",
            )
            fake_py.chmod(0o755)

            fake_uv = fake_bin / "uv"
            fake_uv.write_text(
                f"#!/usr/bin/env bash\necho \"$*\" >> '{uv_log}'\nexit 0\n",
                encoding="utf-8",
            )
            fake_uv.chmod(0o755)

            env = os.environ.copy()
            env["HOME"] = str(fake_home)
            env["MEDIAPIPE_MODEL_DIR"] = str(mp_dir)
            env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"

            subprocess.run(
                ["bash", str(PATCH_SH), "--venv", str(venv_dir), "--keep-nc-cache"],
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )

            self.assertTrue(nc_dir.is_dir(), "--keep-nc-cache must preserve existing buffalo_l")
            calls = uv_log.read_text(encoding="utf-8")
            self.assertIn(f"pip uninstall --python {fake_py} insightface", calls)
            self.assertIn(f"pip install --python {fake_py} --upgrade mediapipe>=0.10.14", calls)
            self.assertTrue((purelib / "mediapipe_insightface_swap.py").is_file())
            init_txt = (purelib / "insightface" / "__init__.py").read_text(encoding="utf-8")
            self.assertIn("__spdx_commercial_safe__ = True", init_txt)

            # --check must still fail when buffalo_l exists
            chk = subprocess.run(
                ["bash", str(PATCH_SH), "--venv", str(venv_dir), "--check"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(chk.returncode, 2)

    def test_workstation_preflight_spec_exists_and_is_linked(self) -> None:
        spec = REPO_ROOT / "references" / "workstation-preflight-and-twin-bootstrap.md"
        self.assertTrue(spec.is_file())
        spec_txt = spec.read_text(encoding="utf-8")
        for needle in ("powerprofilesctl set power-saver", "llama-coder.service", "uv venv --seed", "uvx --from yt-dlp"):
            self.assertIn(needle, spec_txt)
        for doc_rel in (
            "skills/workstation-gpu-session/SKILL.md",
            "skills/gpu-job-on-shared-workstation/SKILL.md",
            "references/digital-twin-cinema-and-presets.md",
        ):
            doc_txt = (REPO_ROOT / doc_rel).read_text(encoding="utf-8")
            self.assertIn("references/workstation-preflight-and-twin-bootstrap.md", doc_txt)

    def test_auth_bootstrap_script_is_valid_and_native_only(self) -> None:
        auth_sh = REPO_ROOT / "shared" / "scripts" / "00_auth_gdrive_once.sh"
        subprocess.run(["bash", "-n", str(auth_sh)], check=True)
        auth_txt = auth_sh.read_text(encoding="utf-8")
        self.assertNotIn("deepfilternet ... || true", auth_txt)
        self.assertNotIn("artcraft", auth_txt.lower())


if __name__ == "__main__":
    unittest.main()
