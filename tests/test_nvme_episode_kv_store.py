#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for shared/scripts/nvme_episode_kv_store.py (#3FS-CUT-E1)."""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

_MOD_PATH = Path(__file__).resolve().parents[1] / "shared" / "scripts" / "nvme_episode_kv_store.py"
_SPEC = importlib.util.spec_from_file_location("nvme_episode_kv_store", _MOD_PATH)
assert _SPEC is not None and _SPEC.loader is not None
store_mod = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = store_mod
_SPEC.loader.exec_module(store_mod)


class NvmeEpisodeKvStoreTest(unittest.TestCase):
    def test_spill_dedup_persistence_restart_and_crc_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = store_mod.NvmeEpisodeKvStore(tmp)
            self.assertTrue(store.should_spill_for_media_stage(resident_llm_vram_mib=3600, media_stage_vram_mib=1400))
            self.assertFalse(store.should_spill_for_media_stage(resident_llm_vram_mib=2500, media_stage_vram_mib=1500))

            tokens = list(range(512))
            payloads = [b"A" * 512, b"B" * 512]
            res1 = store.spill_prefix_chain(
                slot_id="ep-01",
                descriptor_sha256="desc-1",
                token_ids=tokens,
                chunk_payloads=payloads,
                nvme_free_mib=32768,
                bounce_ram_mib=128,
                recurrent_sha256="rec-1",
            )
            self.assertTrue(res1["ok"])
            self.assertEqual((2, 0), (res1["written_chunks"], res1["reused_chunks"]))

            # Re-instantiate on same root: manifest & TBW counter persist across restarts
            reloaded = store_mod.NvmeEpisodeKvStore(tmp)
            self.assertGreater(reloaded.daily_written_mib, 0.0)

            # Re-spill unchanged prefix with same recurrent hash reuses both chunks (0 new bytes)
            res2 = reloaded.spill_prefix_chain(
                slot_id="ep-01",
                descriptor_sha256="desc-1",
                token_ids=tokens,
                chunk_payloads=payloads,
                nvme_free_mib=32768,
                bounce_ram_mib=64,
                recurrent_sha256="rec-1",
            )
            self.assertTrue(res2["ok"])
            self.assertEqual((0, 2), (res2["written_chunks"], res2["reused_chunks"]))
            self.assertEqual(2, res2["version"])

            restored = reloaded.restore_prefix_chain(slot_id="ep-01", descriptor_sha256="desc-1")
            self.assertTrue(restored["ok"])
            self.assertEqual(payloads, restored["payloads"])
            self.assertLess(restored["elapsed_s"], 0.5)

            # Corrupt chunk triggers CRC32 failure on restore AND gets healed instead of reused on spill
            first_key = store_mod.compute_chunk_key("desc-1", tokens[:256])
            cpath = Path(tmp) / f"{first_key}.3fsk"
            buf = bytearray(cpath.read_bytes())
            buf[120] ^= 0xAA
            cpath.write_bytes(bytes(buf))
            bad = reloaded.restore_prefix_chain(slot_id="ep-01", descriptor_sha256="desc-1")
            self.assertEqual((False, "CRC32_MISMATCH"), (bad["ok"], bad["reason"]))

            healed = reloaded.spill_prefix_chain(
                slot_id="ep-01",
                descriptor_sha256="desc-1",
                token_ids=tokens,
                chunk_payloads=payloads,
                nvme_free_mib=32768,
                recurrent_sha256="rec-1",
            )
            self.assertEqual((1, 1), (healed["written_chunks"], healed["reused_chunks"]))
            self.assertTrue(reloaded.restore_prefix_chain(slot_id="ep-01", descriptor_sha256="desc-1")["ok"])

            # Cross-slot payload conflict against valid chunk fails closed without clobbering slot-a
            conflict = reloaded.spill_prefix_chain(
                slot_id="ep-02",
                descriptor_sha256="desc-1",
                token_ids=tokens,
                chunk_payloads=[b"Z" * 512, b"B" * 512],
                nvme_free_mib=32768,
                recurrent_sha256="rec-1",
            )
            self.assertEqual((False, "CHUNK_PAYLOAD_CONFLICT"), (conflict["ok"], conflict["reason"]))
            self.assertEqual(payloads, reloaded.restore_prefix_chain(slot_id="ep-01", descriptor_sha256="desc-1")["payloads"])

            # Corrupt manifest fails closed instead of silently resetting TBW & slots
            manifest = Path(tmp) / "manifest.json"
            manifest.write_bytes(b"{corrupt")
            with self.assertRaises(store_mod.ManifestCorruptionError):
                store_mod.NvmeEpisodeKvStore(tmp)

    def test_enforces_scratch_reserve_slot_id_empty_chain_tbw_and_symlink_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tiny_policy = store_mod.SpillPolicy(daily_tbw_cap_mib=0)
            store = store_mod.NvmeEpisodeKvStore(tmp, policy=tiny_policy)
            self.assertEqual(
                "INVALID_SLOT_ID",
                store.spill_prefix_chain(
                    slot_id="..",
                    descriptor_sha256="d",
                    token_ids=[1, 2],
                    chunk_payloads=[b"x"],
                    nvme_free_mib=32768,
                )["reason"],
            )
            self.assertEqual(
                "EMPTY_TOKEN_CHAIN",
                store.spill_prefix_chain(
                    slot_id="ep-02",
                    descriptor_sha256="d",
                    token_ids=[],
                    chunk_payloads=[],
                    nvme_free_mib=32768,
                )["reason"],
            )
            # Exactly at 24576 MiB free still breaches once a 4 KiB frame is subtracted
            exact_edge = store.spill_prefix_chain(
                slot_id="ep-02",
                descriptor_sha256="d",
                token_ids=[1, 2],
                chunk_payloads=[b"x"],
                nvme_free_mib=24576,
            )
            self.assertEqual("NVME_SCRATCH_RESERVE_BREACHED", exact_edge["reason"])

            over_ram = store.spill_prefix_chain(
                slot_id="ep-02",
                descriptor_sha256="d",
                token_ids=[1, 2],
                chunk_payloads=[b"x"],
                nvme_free_mib=32768,
                bounce_ram_mib=257,
            )
            self.assertEqual("BOUNCE_RAM_CAP_EXCEEDED", over_ram["reason"])

            over_tbw = store.spill_prefix_chain(
                slot_id="ep-02",
                descriptor_sha256="d",
                token_ids=[1, 2],
                chunk_payloads=[b"x"],
                nvme_free_mib=32768,
                bounce_ram_mib=64,
            )
            self.assertEqual("DAILY_TBW_CAP_EXCEEDED", over_tbw["reason"])

            with self.assertRaises(ValueError):
                store.spill_prefix_chain(
                    slot_id="ep-02",
                    descriptor_sha256="d",
                    token_ids=[True],
                    chunk_payloads=[b"x"],
                    nvme_free_mib=32768,
                )

            # memoryview decode accepted
            frame = store_mod.encode_3fsk_chunk(chunk_key="k", token_count=2, payload=b"ok")
            self.assertTrue(store_mod.decode_3fsk_chunk(memoryview(frame), expected_chunk_key="k")["ok"])

            key = store_mod.compute_chunk_key("d", [1, 2])
            decoy = Path(tmp) / "decoy"
            decoy.write_bytes(b"z")
            os.symlink(decoy, Path(tmp) / f"{key}.3fsk")
            sym = store.spill_prefix_chain(
                slot_id="ep-02",
                descriptor_sha256="d",
                token_ids=[1, 2],
                chunk_payloads=[b"x"],
                nvme_free_mib=32768,
            )
            self.assertEqual((False, "SYMLINKED_CHUNK_FORBIDDEN"), (sym["ok"], sym["reason"]))


if __name__ == "__main__":
    unittest.main()
