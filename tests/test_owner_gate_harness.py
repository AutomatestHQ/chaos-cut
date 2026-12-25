#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Offline unit tests for #5 C2PA signing_mode switch, flash-screen calibration harness, and provisional inventory."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
HOUSE_JSON = REPO_ROOT / "shared" / "house-standards.json"


def _load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ogh = _load_module("_test_owner_gate_harness", "shared/scripts/owner_gate_harness.py")
cog = _load_module("_test_check_owner_gates", "scripts/setup/check_owner_gates.py")
fs = _load_module("_test_flash_screen", "skills/publish-gate/scripts/flash_screen.py")
pg = _load_module("_test_publish_gate", "skills/publish-gate/scripts/publish_gate.py")


def _synthetic_der_cert(body_len: int = 24) -> bytes:
    """Build a minimal valid ASN.1 DER SEQUENCE envelope (offline, zero crypto secrets)."""
    body = bytes((i * 17 + 3) % 256 for i in range(body_len))
    if body_len < 0x80:
        return bytes([0x30, body_len]) + body
    len_bytes = body_len.to_bytes((body_len.bit_length() + 7) // 8, "big")
    return bytes([0x30, 0x80 | len(len_bytes)]) + len_bytes + body


def _pem_cert(body_len: int = 24) -> str:
    b64 = base64.b64encode(_synthetic_der_cert(body_len)).decode("ascii")
    return f"-----BEGIN CERTIFICATE-----\n{b64}\n-----END CERTIFICATE-----\n"


def _write_house_clone(
    td: Path,
    *,
    filename: str = "house.json",
    signing_mode: object = "local_dev_ca",
    accepted_validation_failure: object = "signingCredential.untrusted (local test CA, no public trust list yet; issue #74)",
    cert_chain_path: str | None = None,
    house_max_per_second: float | None = None,
) -> Path:
    data = json.loads(HOUSE_JSON.read_text(encoding="utf-8"))
    c2pa = data["publish_gate"]["hidden_markers"]["c2pa"]
    c2pa["signing_mode"] = signing_mode
    c2pa["accepted_validation_failure"] = accepted_validation_failure
    if cert_chain_path is not None:
        c2pa["cert_chain_path"] = cert_chain_path
    if house_max_per_second is not None:
        data["ambient"]["flash_house_max_per_second"] = house_max_per_second
    out = td / filename
    out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return out


class TestC2PASigningModeSwitch(unittest.TestCase):
    def test_repo_default_is_local_dev_ca_with_zero_regression(self) -> None:
        res = ogh.resolve_c2pa_signing_config(house_path=HOUSE_JSON)
        self.assertTrue(res["ok"])
        self.assertEqual(res["signing_mode"], "local_dev_ca")
        self.assertEqual(res["effective_mode"], "local_dev_ca")
        self.assertFalse(res["require_trusted_c2pa"])
        self.assertTrue(res["waiver_active"])
        self.assertEqual(res["errors"], [])

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ogh.main(["c2pa-check"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["signing_mode"], "local_dev_ca")

    def test_rejects_unknown_bool_empty_whitespace_signing_modes(self) -> None:
        bad_values = [
            True,
            False,
            None,
            0,
            1,
            "",
            "   ",
            "\t\n",
            " local_dev_ca",
            "local_dev_ca ",
            "public_trust_cert ",
            "self_signed",
            "LOCAL_DEV_CA",
            ["local_dev_ca"],
            {"mode": "local_dev_ca"},
        ]
        for bad in bad_values:
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                ogh.parse_signing_mode(bad)

        with tempfile.TemporaryDirectory() as td:
            for bad in (True, False, "", "   ", "bogus_mode"):
                hp = _write_house_clone(Path(td), signing_mode=bad)
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = ogh.main(["c2pa-check", "--house-json", str(hp)])
                self.assertEqual(rc, 1, msg=f"CLI must fail closed on {bad!r}")
                rep = cog.inspect_owner_gates(hp)
                self.assertIn("c2pa.signing_mode.schema", {g["id"] for g in rep["open_gates"]})

    def test_public_trust_cert_passes_with_valid_external_0600_and_0400_cert(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hp = _write_house_clone(
                root,
                signing_mode="public_trust_cert",
                accepted_validation_failure="none (public CA enrolled)",
            )
            cert_0600 = root / "chain_600.pem"
            cert_0600.write_text(_pem_cert(24) + _pem_cert(160), encoding="utf-8")
            os.chmod(cert_0600, 0o600)

            res = ogh.resolve_c2pa_signing_config(house_path=hp, cert_chain_path=cert_0600, env={})
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["signing_mode"], "public_trust_cert")
            self.assertEqual(res["effective_mode"], "public_trust_cert")
            self.assertTrue(res["require_trusted_c2pa"])
            self.assertEqual(res["cert_chain"]["certificate_count"], 2)
            self.assertEqual(res["cert_chain"]["file_mode"], "0o600")

            # Also verify 0o400 via environment variable.
            cert_0400 = root / "chain_400.pem"
            cert_0400.write_text(_pem_cert(40), encoding="utf-8")
            os.chmod(cert_0400, 0o400)
            try:
                res2 = ogh.resolve_c2pa_signing_config(
                    house_path=hp,
                    env={ogh.C2PA_CERT_CHAIN_ENV: str(cert_0400)},
                )
                self.assertTrue(res2["ok"], res2)
                self.assertEqual(res2["cert_chain"]["file_mode"], "0o400")
                self.assertEqual(res2["cert_chain"]["certificate_count"], 1)
            finally:
                os.chmod(cert_0400, 0o600)

    def test_public_trust_cert_fails_closed_never_falls_back_to_local_dev_ca(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hp_clean = _write_house_clone(
                root,
                signing_mode="public_trust_cert",
                accepted_validation_failure="none (public CA enrolled)",
            )

            # 1. Missing cert path.
            res_missing = ogh.resolve_c2pa_signing_config(house_path=hp_clean, env={})
            self.assertFalse(res_missing["ok"])
            self.assertEqual(res_missing["effective_mode"], "public_trust_cert")
            self.assertTrue(res_missing["require_trusted_c2pa"])

            # 2. Nonexistent path.
            res_nofile = ogh.resolve_c2pa_signing_config(
                house_path=hp_clean,
                cert_chain_path=root / "does_not_exist.pem",
                env={},
            )
            self.assertFalse(res_nofile["ok"])
            self.assertEqual(res_nofile["effective_mode"], "public_trust_cert")

            # 3. Symlink cert path.
            real_cert = root / "real.pem"
            real_cert.write_text(_pem_cert(), encoding="utf-8")
            os.chmod(real_cert, 0o600)
            sym_cert = root / "link.pem"
            os.symlink(real_cert, sym_cert)
            res_sym = ogh.resolve_c2pa_signing_config(house_path=hp_clean, cert_chain_path=sym_cert, env={})
            self.assertFalse(res_sym["ok"])
            self.assertTrue(any("Symlink" in e for e in res_sym["errors"]))

            # 4. Forbidden permissions (0o644, 0o640, 0o700, 0o444).
            for bad_mode in (0o644, 0o640, 0o700, 0o444):
                p = root / f"bad_{oct(bad_mode)}.pem"
                p.write_text(_pem_cert(), encoding="utf-8")
                os.chmod(p, bad_mode)
                res_perm = ogh.resolve_c2pa_signing_config(house_path=hp_clean, cert_chain_path=p, env={})
                self.assertFalse(res_perm["ok"], f"Mode {oct(bad_mode)} must fail")
                self.assertEqual(res_perm["effective_mode"], "public_trust_cert")

            # 5. Private key inside cert file must be rejected.
            pk_header = "-----BEGIN " + "EC PRIVATE KEY-----"
            pk_footer = "-----END " + "EC PRIVATE KEY-----"
            pk_file = root / "with_key.pem"
            pk_file.write_text(_pem_cert() + f"{pk_header}\nAAAA\n{pk_footer}\n", encoding="utf-8")
            os.chmod(pk_file, 0o600)
            res_pk = ogh.resolve_c2pa_signing_config(house_path=hp_clean, cert_chain_path=pk_file, env={})
            self.assertFalse(res_pk["ok"])
            self.assertTrue(any("Private key" in e for e in res_pk["errors"]))

            # 6. Invalid DER / garbage PEM rejected.
            bad_der = root / "bad_der.pem"
            bad_der.write_text("-----BEGIN CERTIFICATE-----\nQUFBQQ==\n-----END CERTIFICATE-----\n", encoding="utf-8")
            os.chmod(bad_der, 0o600)
            res_der = ogh.resolve_c2pa_signing_config(house_path=hp_clean, cert_chain_path=bad_der, env={})
            self.assertFalse(res_der["ok"])

            # 7. Active waiver in accepted_validation_failure fails closed even with valid cert.
            hp_waiver = _write_house_clone(root, filename="house_waiver.json", signing_mode="public_trust_cert")
            res_waiver = ogh.resolve_c2pa_signing_config(house_path=hp_waiver, cert_chain_path=real_cert, env={})
            self.assertFalse(res_waiver["ok"])
            self.assertTrue(any("waiver" in e for e in res_waiver["errors"]))

            # 8. Cert path inside repo root fails closed (use synthetic repo_root=root).
            res_inrepo = ogh.resolve_c2pa_signing_config(
                house_path=hp_clean,
                cert_chain_path=real_cert,
                repo_root=root,
                env={},
            )
            self.assertFalse(res_inrepo["ok"])
            self.assertTrue(any("outside repository root" in e for e in res_inrepo["errors"]))

    def test_publish_gate_enforces_signing_mode_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_mp4 = root / "final.mp4"
            fake_mp4.write_bytes(b"ftypmp42")
            manifest = {
                "schema": "video-producer/publish-manifest/v1",
                "video_id": "v1",
                "brand": "retro",
                "format": "short",
                "platform": "youtube",
                "publish": False,
                "visibility": "private",
                "metadata_file": "meta.json",
                "games": [],
                "rights": {"monetised": False, "commentary_present": True},
                "ai": {"ai_presenter": True, "embedded_provenance": {"methods": ["xmp-iptc", "c2pa"]}},
                "declarations": {},
                "dubbing": {},
                "captions": {},
                "delivery": {"target": "drive-job-folder"},
            }
            orig_hs = pg.hs

            def _hs_public(key: str):
                if key == "publish_gate.hidden_markers.c2pa.signing_mode":
                    return "public_trust_cert"
                return orig_hs(key)

            g = pg.Gate(manifest, root, fake_mp4, "pre-delivery", pg.dt.date(2026, 12, 25), root / "out", None)
            g.group = "ai.provenance"
            with mock.patch.object(pg, "hs", side_effect=_hs_public), mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(ogh.C2PA_CERT_CHAIN_ENV, None)
                g._check_trusted_c2pa(["xmp-iptc", "c2pa"])
            self.assertTrue(any(r["id"] == "ai.provenance.c2pa_signing_mode" and r["status"] == "FAIL" for r in g.results))

            def _hs_bad_mode(key: str):
                if key == "publish_gate.hidden_markers.c2pa.signing_mode":
                    return True
                return orig_hs(key)

            g2 = pg.Gate(manifest, root, fake_mp4, "pre-delivery", pg.dt.date(2026, 12, 25), root / "out", None)
            g2.group = "ai.provenance"
            with mock.patch.object(pg, "hs", side_effect=_hs_bad_mode):
                g2._check_trusted_c2pa(["xmp-iptc", "c2pa"])
            self.assertTrue(any(r["id"] == "ai.provenance.c2pa_signing_mode" and r["status"] == "FAIL" for r in g2.results))


class TestFlashScreenCalibrationHarness(unittest.TestCase):
    @staticmethod
    def _calm_series(frames: int = 60) -> list[float]:
        return [round(0.30 + 0.02 * ((i % 6) / 5.0), 4) for i in range(frames)]

    @staticmethod
    def _strobe_series(frames: int = 60, half_period: int = 3) -> list[float]:
        return [0.05 if (i // half_period) % 2 == 0 else 0.85 for i in range(frames)]

    def test_deterministic_proposal_atomic_0600_and_never_mutates_house_json(self) -> None:
        house_before = HOUSE_JSON.read_bytes()
        house_sha_before = hashlib.sha256(house_before).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fixture = {
                "schema": "chaos-cut/flash-calibration-fixture/v1",
                "samples": [
                    {
                        "id": "z_strobe_full",
                        "label": "strobe",
                        "fps": 30,
                        "luminance_series": self._strobe_series(60, half_period=3),
                    },
                    {
                        "id": "a_calm_deltas",
                        "label": "benign",
                        "fps": 30,
                        "start_luminance": 0.4,
                        "luminance_deltas": [0.01, -0.01] * 29,
                    },
                    {
                        "id": "m_calm_series",
                        "label": "benign",
                        "fps": 30,
                        "luminance_series": self._calm_series(60),
                    },
                ],
            }
            inp = root / "fixture.json"
            inp.write_text(json.dumps(fixture), encoding="utf-8")
            out1 = root / "proposal_1.json"
            out2 = root / "proposal_2.json"

            buf1, buf2 = io.StringIO(), io.StringIO()
            with redirect_stdout(buf1):
                rc1 = ogh.main(["flash-calibrate", "--input", str(inp), "--out", str(out1)])
            with redirect_stdout(buf2):
                rc2 = ogh.main(["flash-calibrate", "--input", str(inp), "--out", str(out2)])
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)

            b1, b2 = out1.read_bytes(), out2.read_bytes()
            self.assertEqual(b1, b2, "Calibration proposal output must be byte-identical across runs")
            self.assertEqual(stat.S_IMODE(os.stat(out1).st_mode), 0o600)

            prop = json.loads(b1.decode("utf-8"))
            self.assertEqual(prop["schema"], "chaos-cut/flash-calibration-proposal/v1")
            self.assertTrue(prop["owner_approval_required"])
            self.assertFalse(prop["auto_mutated_house_standards"])
            self.assertEqual(prop["house_standards_sha256"], house_sha_before)
            self.assertEqual(prop["recommendation_status"], "keep_current")
            self.assertEqual(prop["summary"]["false_positives"], 0)
            self.assertEqual(prop["summary"]["false_negatives"], 0)
            self.assertEqual(prop["summary"]["accuracy"], 1.0)
            # Samples are deterministically sorted by id.
            self.assertEqual([s["id"] for s in prop["samples"]], ["a_calm_deltas", "m_calm_series", "z_strobe_full"])
            # Thresholds match publish_gate flash_screen single source of truth.
            expected_thr = fs.load_flash_thresholds()
            self.assertEqual(
                prop["current_thresholds"]["ambient.flash_house_max_per_second"],
                expected_thr["house_max_per_second"],
            )
            self.assertEqual(HOUSE_JSON.read_bytes(), house_before)

    def test_reuses_house_thresholds_dynamically_and_proposes_adjustment(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Stricter house_max_per_second=0.5 causes a 1.0 flash/s benign clip to false-positive,
            # while strobe is at 4.5 flashes/s -> proposes midpoint capped at WCAG limit.
            hp = _write_house_clone(root, house_max_per_second=0.5)
            # 1 flash/s benign sequence: 0.1 -> 0.7 -> 0.1 -> 0.7 once per 30 frames (3 changes / 2 = 1.5 -> wait: 2 reversals = 1.0 flash/s).
            benign_1hz = [0.1] * 8 + [0.7] * 8 + [0.1] * 8 + [0.7] * 6
            fixture = {
                "samples": [
                    {"id": "benign_1hz", "label": "benign", "fps": 30, "luminance_series": benign_1hz},
                    {"id": "strobe_fast", "label": "strobe", "fps": 30, "luminance_series": self._strobe_series(60, half_period=3)},
                ]
            }
            inp = root / "fix.json"
            inp.write_text(json.dumps(fixture), encoding="utf-8")
            out = root / "prop.json"
            prop = ogh.calibrate_flash_thresholds(inp, out_path=out, house_path=hp)
            self.assertEqual(prop["current_thresholds"]["ambient.flash_house_max_per_second"], 0.5)
            self.assertEqual(prop["recommendation_status"], "propose_adjustment")
            self.assertGreater(prop["proposed_thresholds"]["ambient.flash_house_max_per_second"], 0.5)
            self.assertLessEqual(
                prop["proposed_thresholds"]["ambient.flash_house_max_per_second"],
                prop["current_thresholds"]["ambient.flash_max_per_second"],
            )

    def test_rejects_bad_inputs_symlinks_bools_nan_and_same_path_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            good_inp = root / "good.json"
            good_inp.write_text(json.dumps({
                "samples": [{"id": "c1", "label": "benign", "luminance_series": [0.2, 0.25, 0.22]}]
            }), encoding="utf-8")

            # Output same as input (direct and via symlinked path).
            with self.assertRaises(ValueError):
                ogh.calibrate_flash_thresholds(good_inp, out_path=good_inp)

            out_sym = root / "out_sym.json"
            os.symlink(root / "target.json", out_sym)
            with self.assertRaises(ValueError):
                ogh.calibrate_flash_thresholds(good_inp, out_path=out_sym)

            # Output targeting shared/house-standards.json forbidden.
            with self.assertRaises(ValueError):
                ogh.calibrate_flash_thresholds(good_inp, out_path=HOUSE_JSON)

            # Symlink input forbidden.
            sym_in = root / "sym_in.json"
            os.symlink(good_inp, sym_in)
            with self.assertRaises(ValueError):
                ogh.calibrate_flash_thresholds(sym_in, out_path=root / "o.json")

            # Oversize input rejected.
            big_in = root / "big.json"
            big_in.write_bytes(b" " * (ogh.MAX_FIXTURE_BYTES + 16))
            with self.assertRaises(ValueError):
                ogh.calibrate_flash_thresholds(big_in, out_path=root / "o2.json")

            # Strict finite & non-bool validation + schema errors.
            bad_payloads = [
                '{"samples": [{"id": "b1", "label": "benign", "fps": true, "luminance_series": [0.1, 0.2]}]}',
                '{"samples": [{"id": "b2", "label": "benign", "luminance_series": [0.1, false]}]}',
                '{"samples": [{"id": "b3", "label": "benign", "luminance_series": [0.1, NaN]}]}',
                '{"samples": [{"id": "b4", "label": "benign", "luminance_series": [0.1, Infinity]}]}',
                '{"samples": [{"id": "b5", "label": "benign", "luminance_deltas": [0.1, -Infinity]}]}',
                '{"samples": [{"id": "b6", "label": "benign", "luminance_series": [0.1, 0.2], "luminance_deltas": [0.1]}]}',
                '{"samples": [{"id": "b7", "label": "unknown", "luminance_series": [0.1, 0.2]}]}',
                '{"samples": [{"id": "dup", "label": "benign", "luminance_series": [0.1, 0.2]}, {"id": "dup", "label": "benign", "luminance_series": [0.1, 0.2]}]}',
                '{"samples": [{"id": "oor", "label": "benign", "start_luminance": 0.9, "luminance_deltas": [0.5]}]}',
            ]
            for idx, raw in enumerate(bad_payloads):
                p = root / f"bad_{idx}.json"
                p.write_text(raw, encoding="utf-8")
                with self.assertRaises(ValueError, msg=f"Should reject payload {idx}: {raw}"):
                    ogh.calibrate_flash_thresholds(p, out_path=root / f"out_bad_{idx}.json")


class TestProvisionalThresholdInventory(unittest.TestCase):
    def test_provisional_inventory_read_only_lists_all_interim_and_provisional_keys(self) -> None:
        house_before = HOUSE_JSON.read_bytes()
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "inventory.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = ogh.main(["provisional-inventory", "--out", str(out)])
            self.assertEqual(rc, 0)
            self.assertEqual(stat.S_IMODE(os.stat(out).st_mode), 0o600)
            rep = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(rep["schema"], "chaos-cut/provisional-threshold-inventory/v1")
            self.assertTrue(rep["read_only"])
            self.assertEqual(rep["promoted_count"], 0)
            self.assertEqual(rep["promote_after_real_uses"], 2)
            keys = {item["key"] for item in rep["items"]}
            for expected_key in (
                "qa_thresholds.matte_flicker.status",
                "qa_thresholds.edge_halo.status",
                "camera.status",
                "ingest.provisional",
                "publish_gate.provisional",
                "ambient.provisional",
                "ambient.qa_motion.provisional",
                "launch_video.provisional",
            ):
                self.assertIn(expected_key, keys)
            self.assertEqual(HOUSE_JSON.read_bytes(), house_before)

            # --strict-zero exits 1 on live repo house-standards.json.
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc_strict = ogh.main(["provisional-inventory", "--strict-zero"])
            self.assertEqual(rc_strict, 1)

            # --strict-zero exits 0 on a synthetic locked house.json.
            clean_house = Path(td) / "clean_house.json"
            clean_house.write_text(json.dumps({
                "retro": {"promote_after_real_uses": 2},
                "qa_thresholds": {"matte_flicker": {"status": "locked"}, "edge_halo": {"status": "locked"}},
                "camera": {"status": "locked"},
                "ingest": {"provisional": False},
                "publish_gate": {"provisional": []},
                "ambient": {"provisional": "", "qa_motion": {"provisional": ""}},
                "launch_video": {"provisional": []},
            }), encoding="utf-8")
            buf3 = io.StringIO()
            with redirect_stdout(buf3):
                rc_clean = ogh.main(["provisional-inventory", "--house-json", str(clean_house), "--strict-zero"])
            self.assertEqual(rc_clean, 0)
            self.assertEqual(json.loads(buf3.getvalue())["count"], 0)

            # Reject --out equal to --house-json or shared/house-standards.json.
            with self.assertRaises(ValueError):
                ogh.collect_provisional_inventory(house_path=clean_house, out_path=clean_house)
            with self.assertRaises(ValueError):
                ogh.collect_provisional_inventory(house_path=HOUSE_JSON, out_path=HOUSE_JSON)


class TestCut48R1SecurityRegressions(unittest.TestCase):
    def test_p1_1_rejects_symlink_ancestors_and_repo_alias_pairs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real_dir = root / "real_dir"
            real_dir.mkdir()
            cert = real_dir / "chain.pem"
            cert.write_text(_pem_cert(), encoding="utf-8")
            os.chmod(cert, 0o600)

            sym_parent = root / "sym_parent"
            os.symlink(real_dir, sym_parent)
            with self.assertRaises(ValueError) as ctx:
                ogh.validate_external_cert_chain(sym_parent / "chain.pem", repo_root=root / "other_repo")
            self.assertIn("Symlink component", str(ctx.exception))

            # Cross-pair repo alias: symlinked repo_root pointing at real_dir must also block cert inside it.
            link_repo = root / "link_repo"
            os.symlink(real_dir, link_repo)
            with self.assertRaises(ValueError) as ctx2:
                ogh._ensure_outside_repo(cert, link_repo)
            self.assertIn("outside repository root", str(ctx2.exception))

            # Symlink followed by '..' traversal (dir_a/sym/../cert.pem and dir_a/sym/../evil_out.json) must fail closed.
            dir_a = root / "dir_a"
            dir_b = root / "dir_b"
            dir_b_sub = dir_b / "sub"
            dir_a.mkdir()
            dir_b_sub.mkdir(parents=True)
            cert_in_b = dir_b / "cert.pem"
            cert_in_b.write_text(_pem_cert(), encoding="utf-8")
            os.chmod(cert_in_b, 0o600)
            os.symlink(dir_b_sub, dir_a / "sym")

            with self.assertRaises(ValueError) as ctx3:
                ogh.validate_external_cert_chain(dir_a / "sym" / ".." / "cert.pem", repo_root=root / "other_repo")
            self.assertIn("Symlink component", str(ctx3.exception))

            with self.assertRaises(ValueError) as ctx4:
                ogh._atomic_write_json(dir_a / "sym" / ".." / "evil_out.json", {"ok": True})
            self.assertIn("Symlink component", str(ctx4.exception))
            self.assertFalse((dir_b / "evil_out.json").exists())
            self.assertFalse((dir_a / "evil_out.json").exists())

    def test_p1_2_cert_chain_rejects_non_owner_uid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cert = root / "chain.pem"
            cert.write_text(_pem_cert(), encoding="utf-8")
            os.chmod(cert, 0o600)
            wrong_uid = os.geteuid() + 1 if hasattr(os, "geteuid") else 99999
            with mock.patch.object(ogh.os, "geteuid", return_value=wrong_uid):
                with self.assertRaises(ValueError) as ctx:
                    ogh.validate_external_cert_chain(cert, repo_root=root / "other_repo")
            self.assertIn("owner uid", str(ctx.exception))

    def test_p1_3_atomic_write_rejects_symlink_ancestor_before_mkdir_and_closes_fd_on_fchmod_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real_target_dir = root / "real_out"
            real_target_dir.mkdir()
            sym_out_dir = root / "sym_out"
            os.symlink(real_target_dir, sym_out_dir)

            nested_out = sym_out_dir / "should_not_exist" / "out.json"
            with self.assertRaises(ValueError) as ctx:
                ogh._atomic_write_json(nested_out, {"ok": True})
            self.assertIn("Symlink component", str(ctx.exception))
            self.assertFalse((real_target_dir / "should_not_exist").exists())

            # If os.fchmod raises before os.fdopen, fd is closed and temp file is removed.
            clean_dir = root / "clean_out"
            clean_dir.mkdir()
            closed_fds: list[int] = []
            orig_close = os.close

            def _track_close(fd: int) -> None:
                closed_fds.append(fd)
                orig_close(fd)

            with mock.patch.object(ogh.os, "fchmod", side_effect=PermissionError("denied")), \
                 mock.patch.object(ogh.os, "close", side_effect=_track_close):
                with self.assertRaises(PermissionError):
                    ogh._atomic_write_json(clean_dir / "out.json", {"ok": True})
            self.assertEqual(len(closed_fds), 1)
            self.assertEqual(list(clean_dir.iterdir()), [])

    def test_p1_4_explicit_null_signing_mode_fails_closed_and_passes_house_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hp_null = _write_house_clone(root, filename="house_null.json", signing_mode=None)
            rep = cog.inspect_owner_gates(hp_null)
            self.assertIn("c2pa.signing_mode.schema", {g["id"] for g in rep["open_gates"]})

            # publish_gate: explicit None (from JSON null) fails closed on both non-AI and AI flows.
            fake_mp4 = root / "final.mp4"
            fake_mp4.write_bytes(b"ftypmp42")
            non_ai_manifest = {
                "schema": "video-producer/publish-manifest/v1",
                "video_id": "v_null",
                "brand": "retro",
                "format": "short",
                "platform": "youtube",
                "publish": False,
                "visibility": "private",
                "metadata_file": "meta.json",
                "games": [],
                "rights": {"monetised": False, "commentary_present": True},
                "ai": {},
                "declarations": {},
                "dubbing": {},
                "captions": {},
                "delivery": {"target": "drive-job-folder"},
            }
            orig_hs = pg.hs

            def _hs_null(key: str):
                if key == "publish_gate.hidden_markers.c2pa.signing_mode":
                    return None
                return orig_hs(key)

            g = pg.Gate(non_ai_manifest, root, fake_mp4, "pre-delivery", pg.dt.date(2026, 12, 25), root / "out", None)
            g.group = "ai.provenance"
            with mock.patch.object(pg, "hs", side_effect=_hs_null):
                g.ai_provenance()
            self.assertTrue(any(r["id"] == "ai.provenance.c2pa_signing_mode" and r["status"] == "FAIL" for r in g.results))

            # Verify publish_gate forwards house_standards.PATH into resolve_c2pa_signing_config.
            def _hs_public(key: str):
                if key == "publish_gate.hidden_markers.c2pa.signing_mode":
                    return "public_trust_cert"
                return orig_hs(key)

            g2 = pg.Gate(non_ai_manifest, root, fake_mp4, "pre-delivery", pg.dt.date(2026, 12, 25), root / "out", None)
            g2.group = "ai.provenance"
            custom_house = root / "custom_house.json"
            with mock.patch.object(pg, "hs", side_effect=_hs_public), \
                 mock.patch.object(pg.house_standards, "PATH", custom_house), \
                 mock.patch.object(ogh, "resolve_c2pa_signing_config", return_value={"ok": False, "errors": ["err"]}) as m_res:
                import sys as _sys
                with mock.patch.dict(_sys.modules, {"owner_gate_harness": ogh}):
                    g2._check_trusted_c2pa(["xmp-iptc", "c2pa"])
            m_res.assert_called_once_with(house_path=custom_house, signing_mode_override="public_trust_cert")

    def test_p1_5_provisional_inventory_rejects_excessive_nesting_depth(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            deep: dict = {"status": "interim"}
            for _ in range(ogh.MAX_JSON_DEPTH + 4):
                deep = {"nested": deep}
            hp = Path(td) / "deep_house.json"
            hp.write_text(json.dumps({"retro": {"promote_after_real_uses": 2}, "deep": deep}), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                ogh.collect_provisional_inventory(house_path=hp)
            self.assertIn("nesting depth", str(ctx.exception))

    def test_p2_1_der_validator_rejects_leading_zero_long_form_length(self) -> None:
        # 0x30 0x82 0x00 0x80 + 128 bytes is non-canonical DER (leading 0x00 in length octets).
        non_canon = bytes([0x30, 0x82, 0x00, 0x80]) + (b"\x01" * 128)
        self.assertFalse(ogh._validate_der_sequence(non_canon))
        canon = bytes([0x30, 0x81, 0x80]) + (b"\x01" * 128)
        self.assertTrue(ogh._validate_der_sequence(canon))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "noncanon.pem"
            b64 = base64.b64encode(non_canon).decode("ascii")
            p.write_text(f"-----BEGIN CERTIFICATE-----\n{b64}\n-----END CERTIFICATE-----\n", encoding="utf-8")
            os.chmod(p, 0o600)
            with self.assertRaises(ValueError) as ctx:
                ogh.validate_external_cert_chain(p, repo_root=root / "other_repo")
            self.assertIn("ASN.1 DER SEQUENCE", str(ctx.exception))

    def test_p2_2_flash_thresholds_validate_dicts_and_positive_finite_non_bool(self) -> None:
        base_house = json.loads(HOUSE_JSON.read_text(encoding="utf-8"))
        bad_docs = [
            {**base_house, "ambient": "not-a-dict"},
            {**base_house, "publish_gate": []},
            {**base_house, "publish_gate": {**base_house["publish_gate"], "flash_decode_fps": True}},
            {**base_house, "ambient": {**base_house["ambient"], "flash_luminance_delta": 0}},
            {**base_house, "ambient": {**base_house["ambient"], "flash_max_per_second": -1.0}},
            {**base_house, "ambient": {**base_house["ambient"], "flash_area_pct_max": float("nan")}},
            {**base_house, "ambient": {k: v for k, v in base_house["ambient"].items() if k != "flash_house_max_per_second"}},
        ]
        for idx, doc in enumerate(bad_docs):
            with self.assertRaises(ValueError, msg=f"Bad house doc {idx} must raise ValueError"):
                fs.load_flash_thresholds(doc)

        # CLI catches ValueError cleanly and exits 1.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_hp = root / "bad_house.json"
            bad_hp.write_text(json.dumps({**base_house, "ambient": "oops"}), encoding="utf-8")
            fix = root / "fix.json"
            fix.write_text(json.dumps({"samples": [{"id": "s1", "label": "benign", "luminance_series": [0.2, 0.25]}]}), encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                rc = ogh.main(["flash-calibrate", "--input", str(fix), "--out", str(root / "out.json"), "--house-json", str(bad_hp)])
            self.assertEqual(rc, 1)
            self.assertFalse(json.loads(err.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
