#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Blind A/B pack tool: neutral letters, recorded seed, hidden key, reveal after the pick."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "shared/scripts/blind_ab_pack.py"
STATE = ROOT / ".chaos-engine-state"
STATE.mkdir(exist_ok=True)


class TestBlindPack(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(dir=STATE, prefix="blind-ab-test-")
        self.base = Path(self._t.name)
        self.cands = []
        for i, name in enumerate(("alpha", "beta", "gamma")):
            p = self.base / f"{name}.png"
            p.write_bytes(b"\x89PNG" + name.encode() * 10)
            self.cands.append((name, p))

    def tearDown(self):
        self._t.cleanup()

    def build(self, out, seed=7, cands=None):
        args = [sys.executable, str(TOOL), "build", "--out", str(out), "--seed", str(seed), "--question", "which looks better"]
        for lab, p in (cands or self.cands):
            args += ["--candidate", f"{lab}={p}"]
        return subprocess.run(args, capture_output=True, text=True)

    def test_pack_uses_neutral_letters_and_hides_labels(self):
        out = self.base / "pack1"
        r = self.build(out)
        self.assertEqual(r.returncode, 0, r.stderr)
        names = sorted(p.name for p in out.iterdir() if not p.name.startswith("."))
        self.assertEqual(names, ["A.png", "B.png", "C.png", "README.md"])
        readme = (out / "README.md").read_text()
        for lab, _ in self.cands:
            self.assertNotIn(lab, readme)
            self.assertFalse(any(lab in n for n in names))
        key = json.loads((out / ".key-do-not-share.json").read_text())
        self.assertEqual(key["seed"], 7)
        self.assertEqual(sorted(v["label"] for v in key["letters"].values()), ["alpha", "beta", "gamma"])
        for letter, v in key["letters"].items():
            self.assertEqual((out / f"{letter}.png").read_bytes(), (self.base / v["source"]).read_bytes())

    def test_same_seed_same_order_and_seed_recorded_when_random(self):
        a, b = self.base / "p-a", self.base / "p-b"
        self.build(a, seed=11)
        self.build(b, seed=11)
        ka = json.loads((a / ".key-do-not-share.json").read_text())["letters"]
        kb = json.loads((b / ".key-do-not-share.json").read_text())["letters"]
        self.assertEqual({k: v["label"] for k, v in ka.items()}, {k: v["label"] for k, v in kb.items()})
        orders = set()
        for i in range(12):
            d = self.base / f"rand{i}"
            args = [sys.executable, str(TOOL), "build", "--out", str(d)]
            for lab, p in self.cands:
                args += ["--candidate", f"{lab}={p}"]
            self.assertEqual(subprocess.run(args, capture_output=True).returncode, 0)
            k = json.loads((d / ".key-do-not-share.json").read_text())
            self.assertIsInstance(k["seed"], int)
            orders.add(tuple(k["letters"][x]["label"] for x in sorted(k["letters"])))
        self.assertGreater(len(orders), 1, "random seeds should not always give the same order")

    def test_reveal_maps_the_pick_and_writes_result(self):
        out = self.base / "pack-r"
        self.build(out, seed=3)
        key = json.loads((out / ".key-do-not-share.json").read_text())
        r = subprocess.run([sys.executable, str(TOOL), "reveal", "--out", str(out), "--pick", "b", "--by", "owner"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads((out / "RESULT.json").read_text())
        self.assertEqual(res["pick_label"], key["letters"]["B"]["label"])
        self.assertEqual(res["seed"], 3)
        bad = subprocess.run([sys.executable, str(TOOL), "reveal", "--out", str(out), "--pick", "Z"], capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)

    def test_rejects_bad_inputs(self):
        one = self.build(self.base / "one", cands=self.cands[:1])
        self.assertNotEqual(one.returncode, 0)
        clip = self.base / "clip.mp4"
        clip.write_bytes(b"x")
        mixed = self.build(self.base / "mixed", cands=[self.cands[0], ("clip", clip)])
        self.assertNotEqual(mixed.returncode, 0)
        out = self.base / "again"
        self.assertEqual(self.build(out).returncode, 0)
        self.assertNotEqual(self.build(out).returncode, 0, "must not overwrite an existing pack")
        dup = self.build(self.base / "dup", cands=[self.cands[0], ("alpha", self.cands[1][1])])
        self.assertNotEqual(dup.returncode, 0)


if __name__ == "__main__":
    unittest.main()
