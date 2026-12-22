# SPDX-License-Identifier: Apache-2.0
"""Unit tests for keyframe_evaluator.mjs and render_threejs_framelock.mjs pure helpers."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "shared" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import house_standards  # noqa: E402

KE_MJS = SCRIPTS / "keyframe_evaluator.mjs"
RF_MJS = SCRIPTS / "render_threejs_framelock.mjs"


@unittest.skipUnless(shutil.which("node"), "node is required to test .mjs evaluators")
class TestKeyframeEvaluatorAndFramelock(unittest.TestCase):
    def _run_node(self, script: str) -> dict:
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}")
        return json.loads(proc.stdout)

    def test_unit_bezier_hold_and_quaternion_slerp(self) -> None:
        self.assertLess(len(KE_MJS.read_text(encoding="utf-8").splitlines()), 180)
        res = self._run_node(f"""
import {{ UnitBezier, evaluateCurveTrack, slerpQuaternion }} from {json.dumps(KE_MJS.as_uri())};
const linear = new UnitBezier(0, 0, 1, 1);
const ease = new UnitBezier(0.25, 0.1, 0.25, 1.0);
// Analytical check at parameter u=0.5 for (0.42, 0, 0.58, 1) ease-in-out -> symmetric 0.5
const sym = new UnitBezier(0.42, 0, 0.58, 1);
const holdTrack = {{
  type: "bezier",
  keyframes: [
    {{ position: 0, value: 10, connectedRight: false }},
    {{ position: 2, value: 99 }}
  ]
}};
const qId = [0, 0, 0, 1];
const qNegId = [0, 0, 0, -1];
const qSmall = [0.001, 0, 0, Math.sqrt(1 - 1e-6)];
const qMidShortest = slerpQuaternion(qId, [0, 0, -Math.sin(Math.PI / 8), -Math.cos(Math.PI / 8)], 0.5, {{ shortestArc: true }});
const qAnti = slerpQuaternion(qId, qNegId, 0.5, {{ shortestArc: false }});
const qNonId = [0.5, 0.5, 0.5, 0.5];
const qAntiNonId = slerpQuaternion(qNonId, qNonId.map((x) => -x), 0.5, {{ shortestArc: false }});
const qAntiDot = qNonId.reduce((acc, v, i) => acc + v * qAntiNonId[i], 0);
const noHandlesTrack = {{ type: "bezier", keyframes: [{{ position: 0, value: 0 }}, {{ position: 1, value: 10 }}] }};
const qSmallMid = slerpQuaternion(qId, qSmall, 0.5);
console.log(JSON.stringify({{
  linearErr: Math.abs(linear.evaluate(0.37) - 0.37),
  symErr: Math.abs(sym.evaluate(0.5) - 0.5),
  easeMid: ease.evaluate(0.5),
  holdBefore: evaluateCurveTrack(holdTrack, 1.999),
  holdAt: evaluateCurveTrack(holdTrack, 2.0),
  noHandlesMid: evaluateCurveTrack(noHandlesTrack, 0.5),
  shortW: qMidShortest[3],
  antiNorm: Math.hypot(...qAnti),
  antiW: qAnti[3],
  antiNonIdDot: Math.abs(qAntiDot),
  antiNonIdNorm: Math.hypot(...qAntiNonId),
  smallNorm: Math.hypot(...qSmallMid),
}}));
""")
        self.assertLess(res["linearErr"], 1e-6)
        self.assertLess(res["symErr"], 1e-6)
        self.assertGreater(res["easeMid"], 0.75)
        self.assertEqual(res["holdBefore"], 10)
        self.assertEqual(res["holdAt"], 99)
        self.assertAlmostEqual(res["noHandlesMid"], 5.0, places=6)
        self.assertGreater(res["shortW"], 0.9)
        self.assertAlmostEqual(res["antiNorm"], 1.0, places=6)
        self.assertAlmostEqual(res["antiW"], 0.0, places=6)
        self.assertLess(res["antiNonIdDot"], 1e-6)
        self.assertAlmostEqual(res["antiNonIdNorm"], 1.0, places=6)
        self.assertAlmostEqual(res["smallNorm"], 1.0, places=6)

    def test_framelock_backpressure_reaper_single_process_ban_and_house_crf(self) -> None:
        raw_house = str(house_standards.get("encode.remotion_raw.mp4"))
        expected_crf = int(raw_house.split("crf=")[1].split()[0])
        res = self._run_node(f"""
import {{ EventEmitter }} from "node:events";
import {{
  assertNoSingleProcess,
  buildChromiumArgs,
  buildFfmpegArgs,
  createProcessGroupReaper,
  readHouseRemotionCrf,
  writeFrameWithBackpressure,
}} from {json.dumps(RF_MJS.as_uri())};

let singleBlocked = false;
try {{ assertNoSingleProcess(["--headless", "--single-process"]); }} catch {{ singleBlocked = true; }}
const chrArgs = buildChromiumArgs();
const crf = readHouseRemotionCrf();
const ffArgs = buildFfmpegArgs({{ fps: 30, outputPath: "out.mp4" }});

class ThrottledWritable extends EventEmitter {{
  constructor() {{ super(); this.chunks = 0; this.waited = 0; }}
  write(buf) {{
    this.chunks++;
    if (this.chunks % 2 === 1) {{
      this.waited++;
      setTimeout(() => this.emit("drain"), 5);
      return false;
    }}
    return true;
  }}
}}
const tw = new ThrottledWritable();
for (let i = 0; i < 6; i++) await writeFrameWithBackpressure(tw, Buffer.from([i]));

const killed = [];
const reap = createProcessGroupReaper({{ pid: 4321 }}, (pid, sig) => killed.push([pid, sig]));
const first = reap("SIGTERM");
const second = reap("SIGKILL");

console.log(JSON.stringify({{
  singleBlocked,
  chrHasSingle: chrArgs.includes("--single-process"),
  crf,
  ffArgs,
  chunks: tw.chunks,
  waited: tw.waited,
  killed,
  first,
  second,
}}));
""")
        self.assertTrue(res["singleBlocked"])
        self.assertFalse(res["chrHasSingle"])
        self.assertEqual(res["crf"], expected_crf)
        for token in ("-flags", "+cgop", "-g", "30", "-keyint_min", "-sc_threshold", "0", "-color_range", "tv", "bt709", str(expected_crf)):
            self.assertIn(token, res["ffArgs"])
        self.assertEqual(res["chunks"], 6)
        self.assertEqual(res["waited"], 3)
        self.assertEqual(res["killed"], [[-4321, "SIGTERM"]])
        self.assertTrue(res["first"])
        self.assertFalse(res["second"])


if __name__ == "__main__":
    unittest.main()
