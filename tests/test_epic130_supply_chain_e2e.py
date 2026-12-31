#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""End-to-end supply-chain, SPDX firewall, XML/SSRF, and licence provenance tests for Epic #130 (pure Python)."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SUPPLY_GATE = REPO_ROOT / "scripts" / "media_supply_chain_cve_and_xml_gate.py"
PUBLISH_GATE = REPO_ROOT / "skills" / "publish-gate" / "scripts" / "publish_gate.py"
VERIFY_MODELS = REPO_ROOT / "shared" / "scripts" / "verify_models.py"
VOICE_FW = REPO_ROOT / "shared" / "scripts" / "voice_weights_firewall.py"

sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills" / "asset-licences-log" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills" / "episode-pack-contract" / "scripts"))
sys.path.insert(0, str(REPO_ROOT))

import model_autofetch  # noqa: E402
import pack_check  # noqa: E402
import pack_spdx_firewall  # noqa: E402
import verify_models  # noqa: E402
import voice_weights_firewall  # noqa: E402
from scripts import media_supply_chain_cve_and_xml_gate as sc_gate  # noqa: E402

TODAY = "2026-12-29"
PIN_40 = "e2bf8e4460fc8fa32bba5ea4d94b3233d367b0e4"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_clean_fixtures(root: Path) -> dict[str, Path]:
    root.mkdir(parents=True, exist_ok=True)
    weight_data = b"clean-safetensors-fixture-payload"
    weight_sha = _sha256_bytes(weight_data)
    weights_path = root / "model.safetensors"
    weights_path.write_bytes(weight_data)

    manifest_path = root / "models-manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema": "chaoscut.models_manifest.v1",
                "models": {
                    "clean_model": {
                        "repo": "example-org/clean-model",
                        "revision": PIN_40,
                        "file": "model.safetensors",
                        "sha256": weight_sha,
                        "bytes": len(weight_data),
                        "license": "MIT OR Apache-2.0",
                        "url": "https://example.org/models/" + PIN_40 + "/model.safetensors",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    allowlist_path = root / "model-weights-allowlist.json"
    allowlist_path.write_text(
        json.dumps(
            {
                "schema": "chaoscut.model_weights_allowlist.v1",
                "allowed_spdx": ["MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC"],
                "allowed": {
                    "example-org/clean-model": {
                        "code_spdx": "MIT",
                        "weights_spdx": "MIT OR Apache-2.0",
                        "tokenizer_spdx": "Apache-2.0",
                        "commercial_outputs_ok": True,
                        "pinned_revision": PIN_40,
                    }
                },
                "blocked": {
                    "PramaLLC/BEN3": "Meta custom DINOv3 License backbone",
                    "rvm-mobilenetv3": "GPL-3.0 copyleft weights",
                },
            }
        ),
        encoding="utf-8",
    )

    svg_path = root / "clean.svg"
    svg_path.write_text(
        '<svg viewBox="0 0 16 16"><rect width="16" height="16" fill="#112233"/></svg>',
        encoding="utf-8",
    )

    pack = root / "ep"
    for rel in ("audio", "assets/broll", "data", "scripts", "refs", "plan", "remotion/public/brand", "qa"):
        (pack / rel).mkdir(parents=True, exist_ok=True)
    synth_script = pack / "scripts/synth.py"
    synth_script.write_text("# clean synth\n", encoding="utf-8")
    synth_sha = _sha256_bytes(synth_script.read_bytes())

    bgm = pack / "audio/bgm.wav"
    bgm.write_bytes(b"RIFFclean-bgm")
    bgm_sha = _sha256_bytes(bgm.read_bytes())

    clip = pack / "assets/broll/clip1.mp4"
    clip.write_bytes(b"clean-broll-bytes")
    clip_sha = _sha256_bytes(clip.read_bytes())

    (pack / "refs/lic.txt").write_text("CC-BY-4.0 test copy\n", encoding="utf-8")
    (pack / "licences.md").write_text(
        "# Licences\n"
        f"- audio/bgm.wav: self-synthesised via scripts/synth.py (sha256 {bgm_sha})\n"
        f"- assets/broll/clip1.mp4: muted transformative clip https://example.org/clip1 (sha256 {clip_sha})\n",
        encoding="utf-8",
    )
    (pack / "plan/plan.yaml").write_text(
        json.dumps(
            {
                "episode": {"id": "e130"},
                "brand": "retro",
                "timing": {"total_s": 5.0},
                "skills_used": ["episode-pack-contract"],
                "features": {"has_bgm": True},
            }
        ),
        encoding="utf-8",
    )
    (pack / "remotion/public/brand/brand-kit.json").write_text(
        json.dumps({"brand": "retro", "palette": {"bg": "#000000"}, "fonts": {"body": "Handjet"}}),
        encoding="utf-8",
    )
    (pack / "data/publish_metadata.json").write_text(
        json.dumps({"title": "Clean Short", "description": "Clean description"}),
        encoding="utf-8",
    )
    publish_manifest = pack / "data/publish_manifest.json"
    publish_manifest.write_text(
        json.dumps(
            {
                "schema": "video-producer/publish-manifest/v1",
                "video_id": "e130-clean",
                "brand": "retro",
                "format": "short",
                "platform": "youtube",
                "publish": False,
                "visibility": "private",
                "metadata_file": "data/publish_metadata.json",
                "games": [],
                "rights": {
                    "monetised": False,
                    "commentary_present": True,
                    "assets_complete": True,
                    "game_audio_in_final": False,
                    "third_party_audio_present": False,
                    "broll_clips": [
                        {
                            "id": "clip1",
                            "file": "assets/broll/clip1.mp4",
                            "sha256": clip_sha,
                            "source_url": "https://example.org/clip1",
                            "source_span": "0:01-0:03",
                            "used_duration_s": 2.0,
                            "audio_stripped": True,
                        }
                    ],
                    "audio_assets": [
                        {
                            "id": "bgm1",
                            "kind": "music",
                            "file": "audio/bgm.wav",
                            "sha256": bgm_sha,
                            "provenance": "self-synthesised",
                            "licence": "MIT OR Apache-2.0",
                            "generator_script": "scripts/synth.py",
                            "generator_sha256": synth_sha,
                        }
                    ],
                },
                "ai": {},
                "declarations": {},
                "dubbing": {},
                "captions": {},
                "delivery": {"target": "drive-job-folder"},
            }
        ),
        encoding="utf-8",
    )

    return {
        "weights": weights_path,
        "manifest": manifest_path,
        "allowlist": allowlist_path,
        "svg": svg_path,
        "pack": pack,
        "publish_manifest": publish_manifest,
    }


def _run_py(script: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


class TestEpic130SupplyChainE2E(unittest.TestCase):
    def test_1_clean_fixtures_pass_both_clis_and_real_repo_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx = _write_clean_fixtures(Path(td))
            r_sc = _run_py(
                SUPPLY_GATE,
                "--manifest", str(fx["manifest"]),
                "--allowlist", str(fx["allowlist"]),
                "--strict-pins",
                "--verify-weight", f"clean_model={fx['weights']}",
                "--xml", str(fx["svg"]),
                "--pack-dir", str(fx["pack"]),
                "--json",
            )
            self.assertEqual(r_sc.returncode, 0, r_sc.stdout + r_sc.stderr)
            self.assertTrue(json.loads(r_sc.stdout)["ok"])

            r_pg = _run_py(
                PUBLISH_GATE,
                str(fx["publish_manifest"]),
                "--phase", "ingest",
                "--only", "structure,rights",
                "--today", TODAY,
                "--json",
            )
            self.assertEqual(r_pg.returncode, 0, r_pg.stdout + r_pg.stderr)
            self.assertEqual(json.loads(r_pg.stdout)["verdict"], "PASS")

        # Real repository manifests pass audit (strict pins on models-manifest.json)
        r_real_m = _run_py(
            VERIFY_MODELS,
            "--audit-manifest",
            "--manifest", str(REPO_ROOT / "shared/models-manifest.json"),
            "--allowlist", str(REPO_ROOT / "shared/model-weights-allowlist.json"),
            "--strict-pins",
        )
        self.assertEqual(r_real_m.returncode, 0, r_real_m.stdout + r_real_m.stderr)

        r_real_fw = _run_py(
            VOICE_FW,
            "--audit-allowlist",
            "--allowlist", str(REPO_ROOT / "shared/model-weights-allowlist.json"),
        )
        self.assertEqual(r_real_fw.returncode, 0, r_real_fw.stdout + r_real_fw.stderr)

    def test_2_tampered_weight_sha256_and_size_and_pickle_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx = _write_clean_fixtures(Path(td))
            orig = fx["weights"].read_bytes()
            fx["weights"].write_bytes(b"X" + orig[1:])
            r_sha = _run_py(
                SUPPLY_GATE,
                "--manifest", str(fx["manifest"]),
                "--verify-weight", f"clean_model={fx['weights']}",
            )
            self.assertNotEqual(r_sha.returncode, 0)
            self.assertIn("sha256 mismatch", r_sha.stderr)

            fx["weights"].write_bytes(orig + b"!")
            r_size = _run_py(
                SUPPLY_GATE,
                "--manifest", str(fx["manifest"]),
                "--verify-weight", f"clean_model={fx['weights']}",
            )
            self.assertNotEqual(r_size.returncode, 0)
            self.assertIn("size mismatch", r_size.stderr)

            link = Path(td) / "link.safetensors"
            link.symlink_to(fx["weights"])
            ok_sym, msg_sym = verify_models.verify_file("clean_model", link, manifest_path=fx["manifest"])
            self.assertFalse(ok_sym)
            self.assertIn("symlink", msg_sym)

            pth = Path(td) / "legacy.pth"
            pth.write_bytes(orig)
            m_data = json.loads(fx["manifest"].read_text(encoding="utf-8"))
            m_data["models"]["legacy_m"] = {
                "repo": "example-org/clean-model",
                "revision": PIN_40,
                "file": "legacy.pth",
                "sha256": _sha256_bytes(orig),
                "bytes": len(orig),
                "license": "MIT",
            }
            fx["manifest"].write_text(json.dumps(m_data), encoding="utf-8")
            ok_pkl, msg_pkl = verify_models.verify_file("legacy_m", pth, manifest_path=fx["manifest"])
            self.assertFalse(ok_pkl)
            self.assertIn("pickle", msg_pkl)

            bad_lock = Path(td) / "bad.lock.json"
            bad_lock.write_text(
                json.dumps(
                    {
                        "models": [
                            {
                                "id": "m-nosha",
                                "kind": "url",
                                "licence": "MIT",
                                "target_dir": str(Path(td) / "m"),
                                "files": [{"path": "w.safetensors", "url": "https://example.org/w.safetensors", "sha256": None, "size": 4}],
                            }
                        ],
                        "binaries": [],
                        "fonts": [],
                    }
                ),
                encoding="utf-8",
            )
            af_res = model_autofetch.ensure_locked_weights("m-nosha", lock_path=bad_lock)
            self.assertFalse(af_res.ok)
            self.assertIn("sha256", af_res.fallback_reason)

    def test_3_non_commercial_copyleft_homoglyph_and_zwsp_fail_closed_everywhere(self) -> None:
        bad_licences = [
            "CC-BY-NC-4.0",
            "GPL-3.0",
            "\u0410GPL-3.0",
            "CC-BY-N\u200bC-4.0",
            "Mixkit Sound Effects Free License",
        ]
        for lic in bad_licences:
            with self.subTest(licence=lic):
                with tempfile.TemporaryDirectory() as td:
                    fx = _write_clean_fixtures(Path(td))
                    m_data = json.loads(fx["manifest"].read_text(encoding="utf-8"))
                    m_data["models"]["clean_model"]["license"] = lic
                    fx["manifest"].write_text(json.dumps(m_data), encoding="utf-8")
                    r_sc = _run_py(SUPPLY_GATE, "--manifest", str(fx["manifest"]))
                    self.assertNotEqual(r_sc.returncode, 0, f"manifest allowed {lic!r}")

                    pm_data = json.loads(fx["publish_manifest"].read_text(encoding="utf-8"))
                    pm_data["rights"]["audio_assets"][0]["licence"] = lic
                    pm_data["rights"]["audio_assets"][0]["attribution_text"] = "Artist Credit"
                    fx["publish_manifest"].write_text(json.dumps(pm_data), encoding="utf-8")
                    r_pg = _run_py(
                        PUBLISH_GATE,
                        str(fx["publish_manifest"]),
                        "--phase", "ingest",
                        "--only", "rights.audio",
                        "--today", TODAY,
                        "--json",
                    )
                    self.assertNotEqual(r_pg.returncode, 0, f"publish_gate allowed {lic!r}")

                    r_pk = _run_py(SUPPLY_GATE, "--pack-dir", str(fx["pack"]))
                    self.assertNotEqual(r_pk.returncode, 0, f"pack-dir allowed {lic!r}")

                    self.assertTrue(
                        pack_spdx_firewall.audit([{"id": "x", "licence": lic, "attribution": "Artist"}]),
                        f"pack_spdx_firewall bypassed {lic!r}",
                    )

        with tempfile.TemporaryDirectory() as td:
            bad_al = Path(td) / "al.json"
            bad_al.write_text(
                json.dumps(
                    {
                        "allowed_spdx": ["MIT", "Apache-2.0"],
                        "allowed": {
                            "bad/model": {
                                "code_spdx": "MIT",
                                "weights_spdx": "CC-BY-NC-4.0",
                                "tokenizer_spdx": "MIT",
                                "commercial_outputs_ok": False,
                                "pinned_revision": PIN_40,
                            }
                        },
                        "blocked": {},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(voice_weights_firewall.WeightsFirewallError):
                voice_weights_firewall.validate_model_weights(
                    "bad/model",
                    weights_spdx="MIT",
                    commercial_outputs_ok=True,
                    pinned_revision=PIN_40,
                    allowlist_path=bad_al,
                )

    def test_4_xxe_ssrf_svg_and_unsafe_manifest_urls_fail_closed(self) -> None:
        sch_https = "https" + "://"
        sch_http = "http" + "://"
        meta_host = "169.254." + "169.254"
        gmeta_host = "metadata.google." + "internal"
        rfc1918_host = "10.0." + "0.1"
        cred_host = "user:pass@" + "example.org"
        bad_svgs = [
            '<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg>&xxe;</svg>',
            f'<svg><image href="{sch_https}example.org/x.png"/></svg>',
            "<svg><script>alert(1)</script></svg>",
            f'<svg><a href="{sch_http}{meta_host}/latest/meta-data/">x</a></svg>',
        ]
        with tempfile.TemporaryDirectory() as td:
            for idx, payload in enumerate(bad_svgs):
                sp = Path(td) / f"bad_{idx}.svg"
                sp.write_text(payload, encoding="utf-8")
                r = _run_py(SUPPLY_GATE, "--xml", str(sp))
                self.assertNotEqual(r.returncode, 0, f"SVG #{idx} was not blocked")

            for bad_url in (
                f"{sch_http}{meta_host}/latest/meta-data/",
                f"{sch_https}{meta_host}/latest/meta-data/",
                f"{sch_https}127.0.0.1/model.bin",
                f"{sch_https}{rfc1918_host}/model.bin",
                f"{sch_https}[::1]/model.bin",
                f"{sch_https}localhost/model.bin",
                f"{sch_https}{gmeta_host}/computeMetadata/v1/",
                f"{sch_https}{cred_host}/model.bin",
                "file:///etc/passwd",
                f"{sch_http}example.org/model.bin",
                "gopher://example.org/1",
                "ftp://example.org/model.bin",
            ):
                with self.subTest(url=bad_url):
                    with self.assertRaises(ValueError):
                        sc_gate.validate_safe_remote_url(bad_url)

            fx = _write_clean_fixtures(Path(td))
            m_data = json.loads(fx["manifest"].read_text(encoding="utf-8"))
            m_data["models"]["clean_model"]["url"] = f"{sch_https}{meta_host}/latest/meta-data/"
            fx["manifest"].write_text(json.dumps(m_data), encoding="utf-8")
            r_url = _run_py(SUPPLY_GATE, "--manifest", str(fx["manifest"]))
            self.assertNotEqual(r_url.returncode, 0)

    def test_5_missing_or_stub_licences_md_and_unlogged_assets_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fx = _write_clean_fixtures(Path(td))
            (fx["pack"] / "licences.md").write_text("# Licences\n- audio/bgm.wav: self-synthesised\n", encoding="utf-8")
            r_sc_miss = _run_py(SUPPLY_GATE, "--pack-dir", str(fx["pack"]))
            self.assertNotEqual(r_sc_miss.returncode, 0)
            self.assertIn("clip1", r_sc_miss.stderr)

            r_pg_miss = _run_py(
                PUBLISH_GATE,
                str(fx["publish_manifest"]),
                "--phase", "pre-delivery",
                "--only", "structure,rights.broll,rights.audio",
                "--today", TODAY,
                "--json",
            )
            self.assertNotEqual(r_pg_miss.returncode, 0)
            fails = [x["id"] for x in json.loads(r_pg_miss.stdout)["results"] if x["status"] == "FAIL"]
            self.assertIn("rights.broll.clip1_in_licences", fails)

            (fx["pack"] / "licences.md").write_text("# Licences\n---\n", encoding="utf-8")
            self.assertIsNotNone(pack_check._content_problem("bgm_and_licences", fx["pack"] / "licences.md"))
            r_pg_stub = _run_py(
                PUBLISH_GATE,
                str(fx["publish_manifest"]),
                "--phase", "pre-delivery",
                "--only", "structure,rights.audio",
                "--today", TODAY,
                "--json",
            )
            self.assertNotEqual(r_pg_stub.returncode, 0)
            fails_stub = [x["id"] for x in json.loads(r_pg_stub.stdout)["results"] if x["status"] == "FAIL"]
            self.assertIn("structure.licences_md", fails_stub)

            (fx["pack"] / "licences.md").unlink()
            r_sc_none = _run_py(SUPPLY_GATE, "--pack-dir", str(fx["pack"]))
            self.assertNotEqual(r_sc_none.returncode, 0)

    def test_6_r1_hardening_regressions(self) -> None:
        sch_https = "https" + "://"
        meta_host = "169.254." + "169.254"
        zone_host = "[fe80::1%25eth0.foo]"
        cred_host = "user:pass@" + "example.org"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fx = _write_clean_fixtures(root)

            # 1. verify_models.py --audit-manifest rejects SSRF URLs incl. IPv6 zone-ID & backslash
            for bad_url in (
                f"{sch_https}{meta_host}/latest/meta-data/",
                f"{sch_https}127.0.0.1/m.safetensors",
                f"{sch_https}{cred_host}/m.safetensors",
                f"{sch_https}{zone_host}/m.safetensors",
                f"{sch_https}example.org\\@127.0.0.1/m.safetensors",
            ):
                with self.subTest(manifest_url=bad_url):
                    m_data = json.loads(fx["manifest"].read_text(encoding="utf-8"))
                    m_data["models"]["clean_model"]["url"] = bad_url
                    fx["manifest"].write_text(json.dumps(m_data), encoding="utf-8")
                    r = _run_py(VERIFY_MODELS, "--audit-manifest", "--manifest", str(fx["manifest"]))
                    self.assertNotEqual(r.returncode, 0, f"verify_models allowed {bad_url!r}")

            # 2. model_autofetch: .pkl blocked, .gguf null sha256 blocked, font GPL/Arphic blocked, ../ traversal blocked
            bad_cases = [
                ("m-pkl", "models", {"kind": "url", "licence": "MIT", "files": [{"path": "w.pkl", "url": "https://example.org/w.pkl", "sha256": "a" * 64, "size": 4}]}),
                ("m-gguf", "models", {"kind": "url", "licence": "MIT", "files": [{"path": "w.gguf", "url": "https://example.org/w.gguf", "sha256": None, "size": 4}]}),
                ("m-trav", "models", {"kind": "url", "licence": "MIT", "files": [{"path": "../escape.safetensors", "url": "https://example.org/e", "sha256": "a" * 64, "size": 4}]}),
                ("f-gpl", "fonts", {"kind": "font", "licence": "GPL-3.0", "files": [{"path": "bad.ttf", "url": "https://example.org/bad.ttf", "sha256": "a" * 64, "size": 4}]}),
                ("f-arphic", "fonts", {"kind": "font", "licence": "Arphic Public License", "files": [{"path": "bad2.ttf", "url": "https://example.org/bad2.ttf", "sha256": "a" * 64, "size": 4}]}),
            ]
            for mid, section, body in bad_cases:
                with self.subTest(autofetch_case=mid):
                    lock_doc = {"models": [], "binaries": [], "fonts": []}
                    entry = {"id": mid, "target_dir": str(root / "target"), **body}
                    lock_doc[section].append(entry)
                    lp = root / f"{mid}.lock.json"
                    lp.write_text(json.dumps(lock_doc), encoding="utf-8")
                    res = model_autofetch.ensure_locked_weights(mid, lock_path=lp)
                    self.assertFalse(res.ok, f"model_autofetch allowed {mid}")

            # 3. --pack-dir fails closed when publish_manifest.json is missing
            fx_nopm = _write_clean_fixtures(root / "nopm")
            fx_nopm["publish_manifest"].unlink()
            r_nopm = _run_py(SUPPLY_GATE, "--pack-dir", str(fx_nopm["pack"]))
            self.assertNotEqual(r_nopm.returncode, 0)
            self.assertIn("publish_manifest", r_nopm.stderr)

            # 4. broll_clips forbidden licence and symlink escape fail closed in both CLIs
            fx_br = _write_clean_fixtures(root / "broll_bad")
            outside = root / "outside.mp4"
            outside.write_bytes(b"secret")
            sym_clip = fx_br["pack"] / "assets/broll/sym.mp4"
            sym_clip.symlink_to(outside)
            pm_br = json.loads(fx_br["publish_manifest"].read_text(encoding="utf-8"))
            pm_br["rights"]["broll_clips"][0]["licence"] = "CC-BY-NC-4.0"
            pm_br["rights"]["broll_clips"][0]["file"] = "assets/broll/sym.mp4"
            fx_br["publish_manifest"].write_text(json.dumps(pm_br), encoding="utf-8")
            r_br_sc = _run_py(SUPPLY_GATE, "--pack-dir", str(fx_br["pack"]))
            self.assertNotEqual(r_br_sc.returncode, 0)
            r_br_pg = _run_py(
                PUBLISH_GATE,
                str(fx_br["publish_manifest"]),
                "--phase", "ingest",
                "--only", "rights.broll",
                "--today", TODAY,
                "--json",
            )
            self.assertNotEqual(r_br_pg.returncode, 0)
            br_fails = [x["id"] for x in json.loads(r_br_pg.stdout)["results"] if x["status"] == "FAIL"]
            self.assertIn("rights.broll.clip1_spdx", br_fails)
            self.assertIn("rights.broll.clip1_file", br_fails)

            # 5. voice_weights_firewall refuses overriding pinned_revision or sha256
            pin_al = root / "pin_al.json"
            good_sha = "1" * 64
            pin_al.write_text(
                json.dumps(
                    {
                        "allowed_spdx": ["MIT", "Apache-2.0"],
                        "allowed": {
                            "pinned/model": {
                                "code_spdx": "MIT",
                                "weights_spdx": "MIT",
                                "tokenizer_spdx": "MIT",
                                "commercial_outputs_ok": True,
                                "pinned_revision": PIN_40,
                                "sha256": good_sha,
                            }
                        },
                        "blocked": {},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(voice_weights_firewall.WeightsFirewallError):
                voice_weights_firewall.validate_model_weights(
                    "pinned/model", pinned_revision="0" * 40, allowlist_path=pin_al
                )
            with self.assertRaises(voice_weights_firewall.WeightsFirewallError):
                voice_weights_firewall.validate_model_weights(
                    "pinned/model", expected_sha256="2" * 64, allowlist_path=pin_al
                )

            # 6. pack_spdx_firewall rejects unknown licences (WTFPL/SSPL-1.0) and forbidden backbone_licence
            for bad_row in (
                {"id": "u1", "licence": "WTFPL"},
                {"id": "u2", "licence": "SSPL-1.0"},
                {"id": "u3", "licence": "CUSTOM"},
                {"id": "b1", "licence": "MIT", "backbone_licence": "Meta DINOv3 License"},
                {"id": "d1", "licence": "MIT", "dataset_provenance": {"commercial_status": "non-commercial"}},
            ):
                with self.subTest(spdx_row=bad_row["id"]):
                    self.assertTrue(pack_spdx_firewall.audit([bad_row]), f"allowed {bad_row}")

            # 7. pack_check rejects trivial 1-word stubs and aligned forbidden markers
            for stub_txt in ("# Licences\nok\n", "# Licences\nn/a\n", "# Licences\n- a: proprietary\n"):
                lp = root / "lic_stub.md"
                lp.write_text(stub_txt, encoding="utf-8")
                self.assertIsNotNone(pack_check._content_problem("bgm_and_licences", lp), stub_txt)

    def test_7_r2_hardening_regressions(self) -> None:
        sch_https = "https" + "://"
        meta_host = "169.254." + "169.254"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # 1. verify_models rejects multi-field license shadowing (weights_license: MIT + license: GPL-3.0)
            fx_sh = _write_clean_fixtures(root / "shadow")
            m_sh = json.loads(fx_sh["manifest"].read_text(encoding="utf-8"))
            m_sh["models"]["clean_model"]["weights_license"] = "MIT"
            m_sh["models"]["clean_model"]["license"] = "GPL-3.0"
            fx_sh["manifest"].write_text(json.dumps(m_sh), encoding="utf-8")
            ok_sh, msg_sh = verify_models.verify_file("clean_model", fx_sh["weights"], manifest_path=fx_sh["manifest"], allowlist_path=fx_sh["allowlist"])
            self.assertFalse(ok_sh)
            self.assertIn("GPL-3.0", msg_sh)
            self.assertTrue(verify_models.audit_manifest(fx_sh["manifest"], fx_sh["allowlist"]))

            # 2. _audit_pack_dir rejects missing sha256-pinned pack file
            fx_miss = _write_clean_fixtures(root / "miss_file")
            (fx_miss["pack"] / "audio/bgm.wav").unlink()
            r_miss = _run_py(SUPPLY_GATE, "--pack-dir", str(fx_miss["pack"]))
            self.assertNotEqual(r_miss.returncode, 0)
            self.assertIn("missing or non-regular file", r_miss.stderr)

            # 3. model_autofetch: SSRF URL, unpinned url .py, pytorch_model.bin, dot path, bool size
            af_cases = [
                ("af-ssrf", {"kind": "url", "licence": "MIT", "files": [{"path": "m.safetensors", "url": f"{sch_https}{meta_host}/m.safetensors", "sha256": "a" * 64, "size": 4}]}),
                ("af-unpin-py", {"kind": "url", "licence": "MIT", "files": [{"path": "handler.py", "url": "https://example.org/handler.py", "sha256": None, "size": 4}]}),
                ("af-ptbin", {"kind": "url", "licence": "MIT", "files": [{"path": "pytorch_model.bin", "url": "https://example.org/pytorch_model.bin", "sha256": "a" * 64, "size": 4}]}),
                ("af-dot", {"kind": "url", "licence": "MIT", "files": [{"path": ".", "url": "https://example.org/x", "sha256": "a" * 64, "size": 4}]}),
                ("af-boolsz", {"kind": "url", "licence": "MIT", "files": [{"path": "m.safetensors", "url": "https://example.org/m", "sha256": "a" * 64, "size": True}]}),
            ]
            for mid, body in af_cases:
                with self.subTest(af_case=mid):
                    lp = root / f"{mid}.lock.json"
                    lp.write_text(json.dumps({"models": [{"id": mid, "target_dir": str(root / "tgt"), **body}], "binaries": [], "fonts": []}), encoding="utf-8")
                    res = model_autofetch.ensure_locked_weights(mid, lock_path=lp)
                    self.assertFalse(res.ok, f"model_autofetch allowed {mid}")

            # 4. pack_spdx_firewall: redistribute_raw=False still requires CC-BY attribution; AND/multi-axis propagates
            for row in (
                {"id": "r1", "licence": "CC-BY-4.0", "redistribute_raw": False},
                {"id": "r2", "licence": "CC-BY-4.0 AND CC0-1.0", "redistribute_raw": True},
                {"id": "r3", "licence": "CC-BY-4.0", "code_licence": "CC0-1.0", "redistribute_raw": True},
            ):
                with self.subTest(ccby_row=row["id"]):
                    self.assertTrue(pack_spdx_firewall.audit([row]), f"bypassed {row}")
            self.assertEqual(pack_spdx_firewall.audit([{"id": "or_ok", "licence": "CC-BY-4.0 OR CC0-1.0"}]), [])

            # 5. HTML-comment smuggling <!-- clip1 --> in licences.md fails both CLIs; substring inside unrelated word fails
            fx_cm = _write_clean_fixtures(root / "comment_smuggle")
            (fx_cm["pack"] / "licences.md").write_text(
                "# Licences\n- audio/bgm.wav: self-synthesised\n<!-- assets/broll/clip1.mp4 -->\n- note: xclip1y\n",
                encoding="utf-8",
            )
            r_cm_sc = _run_py(SUPPLY_GATE, "--pack-dir", str(fx_cm["pack"]))
            self.assertNotEqual(r_cm_sc.returncode, 0)
            self.assertIn("clip1", r_cm_sc.stderr)
            r_cm_pg = _run_py(
                PUBLISH_GATE, str(fx_cm["publish_manifest"]),
                "--phase", "pre-delivery", "--only", "rights.broll", "--today", TODAY, "--json",
            )
            self.assertNotEqual(r_cm_pg.returncode, 0)
            cm_fails = [x["id"] for x in json.loads(r_cm_pg.stdout)["results"] if x["status"] == "FAIL"]
            self.assertIn("rights.broll.clip1_in_licences", cm_fails)

            # 6. verify_models cross-checks blocked repos in URL path segments even on verify_file()
            fx_urlb = _write_clean_fixtures(root / "url_blocked")
            m_ub = json.loads(fx_urlb["manifest"].read_text(encoding="utf-8"))
            m_ub["models"]["clean_model"]["url"] = "https://example.org/PramaLLC/BEN3/model.safetensors"
            fx_urlb["manifest"].write_text(json.dumps(m_ub), encoding="utf-8")
            ok_ub, msg_ub = verify_models.verify_file("clean_model", fx_urlb["weights"], manifest_path=fx_urlb["manifest"], allowlist_path=fx_urlb["allowlist"])
            self.assertFalse(ok_ub)
            self.assertIn("hard-blocked", msg_ub)
            self.assertTrue(verify_models.audit_manifest(fx_urlb["manifest"], fx_urlb["allowlist"]))

            # 7. voice_weights_firewall rejects tampered allowed_spdx outside hard commercial-safe ceiling
            bad_al = root / "bad_ceiling.json"
            bad_al.write_text(
                json.dumps(
                    {
                        "allowed_spdx": ["CUSTOM"],
                        "allowed": {
                            "c/m": {"code_spdx": "CUSTOM", "weights_spdx": "CUSTOM", "tokenizer_spdx": "CUSTOM", "commercial_outputs_ok": True, "pinned_revision": PIN_40}
                        },
                        "blocked": {},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(voice_weights_firewall.WeightsFirewallError):
                voice_weights_firewall.validate_model_weights("c/m", allowlist_path=bad_al)
            self.assertTrue(voice_weights_firewall.audit_allowlist(bad_al))

    def test_8_epic150_forbidden_non_commercial_weights_and_manifest_completeness(self) -> None:
        forbidden_cases = [
            ("codeformer", "sczhou/CodeFormer", "https://example.org/CodeFormer/weights.safetensors"),
            ("gfpgan", "TencentARC/GFPGAN", "https://example.org/GFPGANv1.4/model.safetensors"),
            ("bria_rmbg", "briaai/RMBG-2.0", "https://example.org/briaai/RMBG-2.0/model.safetensors"),
            ("rvm_matte", "PeterL1n/RobustVideoMatting", "https://example.org/rvm/model.safetensors"),
            ("lbm_relight", "jasperai/LBM", "https://example.org/LBM/model.safetensors"),
            ("relightvid", "org/RelightVid", "https://example.org/RelightVid/model.safetensors"),
            ("unirelight", "org/UniRelight", "https://example.org/UniRelight/model.safetensors"),
            ("v_express", "tencent-ailab/V-Express", "https://example.org/V-Express/model.safetensors"),
            ("pct_encoded", "org/clean-name", "https://example.org/%43odeFormer/weights.safetensors"),
            ("dot_sep_gfp", "org/gfp.gan", "https://example.org/gfp%2Dgan/model.safetensors"),
            ("rmbg_v2_us", "org/rmbg-v2.0", "https://example.org/RMBG-2_0/model.safetensors"),
            ("rvm_ver", "org/rvm2", "https://example.org/rvm2/model.safetensors"),
            ("lbm_ver", "org/lbm1", "https://example.org/lbm1/model.safetensors"),
        ]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for key, repo, url in forbidden_cases:
                with self.subTest(forbidden_weight=key):
                    fx = _write_clean_fixtures(root / f"nc_{key}")
                    m_data = json.loads(fx["manifest"].read_text(encoding="utf-8"))
                    m_data["models"][key] = {
                        "repo": repo,
                        "revision": PIN_40,
                        "file": "model.safetensors",
                        "sha256": "a" * 64,
                        "bytes": 1024,
                        "license": "MIT",
                        "url": url,
                    }
                    fx["manifest"].write_text(json.dumps(m_data), encoding="utf-8")
                    # Even without --allowlist, media_supply_chain_cve_and_xml_gate must fail closed.
                    r_m = _run_py(SUPPLY_GATE, "--manifest", str(fx["manifest"]), "--json")
                    self.assertNotEqual(r_m.returncode, 0, f"manifest allowed forbidden weight {key}")
                    payload = json.loads(r_m.stdout)
                    self.assertFalse(payload["ok"])
                    self.assertTrue(
                        any("forbidden non-commercial weight" in e for e in payload["errors"]),
                        payload["errors"],
                    )

                    # Injecting into allowlist.allowed (key or nested url) must also fail closed.
                    al_data = json.loads(fx["allowlist"].read_text(encoding="utf-8"))
                    al_data["allowed"][repo] = {
                        "code_spdx": "MIT",
                        "weights_spdx": "MIT",
                        "tokenizer_spdx": "MIT",
                        "commercial_outputs_ok": True,
                        "pinned_revision": PIN_40,
                        "url": url,
                    }
                    fx["allowlist"].write_text(json.dumps(al_data), encoding="utf-8")
                    r_al = _run_py(SUPPLY_GATE, "--allowlist", str(fx["allowlist"]), "--json")
                    self.assertNotEqual(r_al.returncode, 0, f"allowlist allowed forbidden weight {repo}")

            # Completeness drift cases: missing sha256, null sha256, missing bytes, zero bytes, bool bytes, missing provenance
            completeness_cases = [
                ("missing_sha", lambda e: e.pop("sha256", None)),
                ("null_sha", lambda e: e.__setitem__("sha256", None)),
                ("short_sha", lambda e: e.__setitem__("sha256", "deadbeef")),
                ("missing_bytes", lambda e: e.pop("bytes", None)),
                ("zero_bytes", lambda e: e.__setitem__("bytes", 0)),
                ("bool_bytes", lambda e: e.__setitem__("bytes", True)),
                ("no_source", lambda e: (e.pop("repo", None), e.pop("file", None), e.pop("url", None))),
            ]
            for label, mutator in completeness_cases:
                with self.subTest(completeness_case=label):
                    fx = _write_clean_fixtures(root / f"comp_{label}")
                    m_data = json.loads(fx["manifest"].read_text(encoding="utf-8"))
                    mutator(m_data["models"]["clean_model"])
                    fx["manifest"].write_text(json.dumps(m_data), encoding="utf-8")
                    r_c = _run_py(SUPPLY_GATE, "--manifest", str(fx["manifest"]), "--json")
                    self.assertNotEqual(r_c.returncode, 0, f"manifest allowed incomplete case {label}")
                    self.assertFalse(json.loads(r_c.stdout)["ok"])

    def test_9_epic150_codeql_workflow_dependabot_and_repo_allowlist_coverage(self) -> None:
        import re
        import yaml

        # 1) Verify real repo allowlist explicitly blocks all 8 named non-commercial weights.
        al = json.loads((REPO_ROOT / "shared" / "model-weights-allowlist.json").read_text(encoding="utf-8"))
        blocked_keys_lc = {k.lower() for k in (al.get("blocked") or {})}
        for required_blocked in (
            "codeformer",
            "gfpgan",
            "bria rmbg",
            "rvm",
            "lbm",
            "relightvid",
            "unirelight",
            "v-express",
        ):
            self.assertIn(required_blocked, blocked_keys_lc)

        # 2) Verify SHA-pinned CodeQL SAST workflow covers Python, TypeScript (remotion), and Rust (cc-vello-pipe).
        sec_path = REPO_ROOT / ".github" / "workflows" / "security.yml"
        self.assertTrue(sec_path.is_file(), "missing .github/workflows/security.yml")
        sec_txt = sec_path.read_text(encoding="utf-8")
        sec_wf = yaml.safe_load(sec_txt)
        self.assertIsInstance(sec_wf, dict)
        codeql_job = sec_wf["jobs"]["codeql"]
        matrix_langs = {item["language"] for item in codeql_job["strategy"]["matrix"]["include"]}
        self.assertEqual(matrix_langs, {"python", "javascript-typescript", "rust"})
        self.assertIn("rust/cc-vello-pipe/Cargo.toml", sec_txt)
        self.assertIn("media_supply_chain_cve_and_xml_gate.py", sec_txt)
        self.assertIn("tests.test_epic130_supply_chain_e2e", sec_txt)

        uses_refs = [
            step["uses"]
            for job in (sec_wf.get("jobs") or {}).values()
            for step in (job.get("steps") or [])
            if isinstance(step, dict) and isinstance(step.get("uses"), str)
        ]
        self.assertGreaterEqual(len(uses_refs), 4)
        for ref in uses_refs:
            self.assertRegex(ref, r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?@[0-9a-f]{40}$", f"unpinned action: {ref}")
        analyze_step = next(s for s in codeql_job["steps"] if isinstance(s, dict) and "codeql-action/analyze" in str(s.get("uses", "")))
        self.assertIn("head.repo.full_name == github.repository", str((analyze_step.get("with") or {}).get("upload", "")))

        # 3) Verify .github/dependabot.yml tracks pip, npm, cargo, and github-actions with real manifest dirs.
        dep = yaml.safe_load((REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
        updates = dep["updates"]
        ecos = {u["package-ecosystem"] for u in updates}
        self.assertTrue({"github-actions", "pip", "npm", "cargo"}.issubset(ecos), ecos)
        cargo_dirs = [u["directory"] for u in updates if u["package-ecosystem"] == "cargo"]
        self.assertIn("/rust/cc-vello-pipe", cargo_dirs)
        npm_dirs = [u["directory"] for u in updates if u["package-ecosystem"] == "npm"]
        self.assertIn("/skills/remotion-vertical-short/templates", npm_dirs)
        for u in updates:
            rel_dir = u["directory"].lstrip("/")
            dpath = REPO_ROOT / rel_dir if rel_dir else REPO_ROOT
            self.assertTrue(dpath.is_dir(), f"dependabot directory missing: {u['directory']}")
            if u["package-ecosystem"] == "cargo":
                self.assertTrue((dpath / "Cargo.toml").is_file(), f"missing Cargo.toml in {u['directory']}")
            elif u["package-ecosystem"] == "npm":
                self.assertTrue((dpath / "package.json").is_file(), f"missing package.json in {u['directory']}")


if __name__ == "__main__":
    unittest.main()
