"""CPU-only static checks for the shorts director's five G2 animatic review fixes."""

import ast
import json
import pathlib
import re
import unittest

T = pathlib.Path(__file__).resolve().parent.parent
KIT_TSX = T / 'mc-launch' / 'src' / 'scenes' / 'kit.tsx'
REVEAL_TSX = T / 'mc-launch' / 'src' / 'scenes' / 'reveal.tsx'
REVEAL_SHOT = T / 'shots' / 'reveal.json'
REVEAL_SFX = T / 'shots' / 'reveal.sfx.json'
REVEAL_CUES = T / 'mc-launch' / 'src' / 'cues' / 'reveal.json'
QA_G2 = T / 'qa_g2.py'


def _resolve_cue(words, cue_spec):
    norm = lambda s: s.lower().strip('.,!?;:"\'()')
    target = norm(cue_spec['word'])
    hits = [w for w in words if norm(w['w']) == target or norm(w['w']).startswith(target)]
    occ = cue_spec.get('occurrence', 1)
    assert len(hits) >= occ, f'cue word not found: {cue_spec}'
    w = hits[occ - 1]
    if 'offset_end' in cue_spec:
        return w['e'] + cue_spec['offset_end']
    return w['s'] + cue_spec.get('offset', 0.0)


class TestAnimaticFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kit = KIT_TSX.read_text(encoding='utf-8')
        cls.reveal = REVEAL_TSX.read_text(encoding='utf-8')
        cls.shot = json.loads(REVEAL_SHOT.read_text(encoding='utf-8'))
        cls.sfx = json.loads(REVEAL_SFX.read_text(encoding='utf-8'))
        cls.cues = json.loads(REVEAL_CUES.read_text(encoding='utf-8'))
        cls.qa = QA_G2.read_text(encoding='utf-8')

    # --- Fix 1: near-static freezedetect gate on gfx pass (back + front, drift frozen, no presenter)
    def test_fix1_lazy_gfx_pass_freezes_drift(self):
        # Must not evaluate window.__PASS eagerly at module load (render.ts sets it after import)
        self.assertNotRegex(self.kit, r'export\s+const\s+GFX\s*[:=]')
        self.assertRegex(self.kit, r"export\s+const\s+getPass\s*=\s*\(\)\s*:\s*string\s*=>")
        self.assertRegex(self.kit, r"export\s+const\s+isGfx\s*=\s*\(\)\s*:\s*boolean\s*=>\s*getPass\(\)\s*===\s*'gfx'")

        # reveal.tsx reads PASS lazily, keeps back + front visible for 'gfx', and freezes stage drift via isGfx()
        self.assertIn("PASS === 'gfx'", self.reveal)
        self.assertRegex(self.reveal, r'const\s+DRIFT\s*=\s*isGfx\(\)\s*\?\s*0\s*:\s*1')
        self.assertIn('g3().y(DRIFT *', self.reveal)
        self.assertIn('g2().y(DRIFT *', self.reveal)

    def test_fix1_qa_near_static_gate_fail_closed(self):
        ast.parse(self.qa, filename=str(QA_G2))
        self.assertIn("freezedetect=n={noise}:d={dmin}", self.qa)
        self.assertIn("noise='0.001'", self.qa)
        self.assertIn("freezes(a.gfx)", self.qa)
        self.assertIn("near_static_gfx_no_frozen_span_gt_1_5s", self.qa)
        self.assertIn("near_static_gfx_frozen_total_le_3pct", self.qa)
        self.assertIn("longest <= 1.5", self.qa)
        self.assertIn("total <= 0.03 * DUR", self.qa)
        # Fail closed when gfx file is missing or ffmpeg returns non-zero
        self.assertIn("if not os.path.exists(path):", self.qa)
        self.assertIn("if p.returncode != 0:", self.qa)

    # --- Fix 2: loop nodes and shot timings driven by word cues (not fixed seconds)
    def test_fix2_reveal_shot_uses_word_cues_only(self):
        self.assertIn('t0_cue', self.shot)
        self.assertIn('t1_cue', self.shot)
        self.assertNotIn('t0', self.shot)
        self.assertNotIn('t1', self.shot)
        for st in self.shot['states']:
            self.assertIn('start_cue', st, f"state {st['id']} missing start_cue")
            self.assertNotIn('start', st, f"state {st['id']} has fixed start")
            self.assertNotIn('end', st, f"state {st['id']} has fixed end")
        for kw in self.shot['keywords']:
            self.assertIn('start_cue', kw, f"keyword {kw['text']} missing start_cue")
            self.assertIn('end_cue', kw, f"keyword {kw['text']} missing end_cue")
            self.assertNotIn('start', kw, f"keyword {kw['text']} has fixed start")
            self.assertNotIn('end', kw, f"keyword {kw['text']} has fixed end")

    @unittest.skip('superseded by beat map v3.2: the loop list moved out of the reveal into the B9 S4 shot; entrances/exits now use kit.tsx helpers, covered by test_reveal_motion.py')
    def test_fix2_loop_nodes_driven_by_word_cues_without_overrun(self):
        self.assertIn("const LOOP = ['research', 'plan', 'implement', 'verify', 'review', 'learn']", self.reveal)
        # Loop pills driven by word() cue, guarded by at < END (never END + 1 overrun), single scale thread
        self.assertRegex(self.reveal, r"\.\.\.LOOP\.map\(\(t,\s*i\)\s*=>\s*\{[\s\S]*?word\(t\.slice\(0,\s*5\)")
        self.assertNotIn('Math.min(at, END + 1)', self.reveal)
        self.assertRegex(self.reveal, r'return\s+at\s*<\s*END')
        # Should not have a second duplicate loop highlight pass fighting pills[i].scale
        self.assertNotIn("...['research', 'plan', 'implement', 'verify'].map", self.reveal)

    # --- Fix 3: no single-frame pop-ins (keywords spring in, staggered items, S5 logo mask draw-on)
    @unittest.skip('superseded by beat map v3.2: the loop list moved out of the reveal into the B9 S4 shot; entrances/exits now use kit.tsx helpers, covered by test_reveal_motion.py')
    def test_fix3_no_single_frame_popins(self):
        # Keywords initialize at opacity 0 (kit) and scale 0.92 (reveal), spring in over 10 frames, exit over 6 frames
        self.assertRegex(self.kit, r'export\s+function\s+keywordPill[\s\S]*?opacity=\{0\}')
        self.assertIn('k.scale(0.92)', self.reveal)
        self.assertIn('kw[i].opacity(1, 10 / 60)', self.reveal)
        self.assertIn('kw[i].scale(1, 10 / 60, easeOutBack)', self.reveal)
        self.assertIn('kw[i].opacity(0, 6 / 60)', self.reveal)

        # Staggered S3 links/nodes and sprung loop pills
        self.assertIn('sequence(0.02, ...links.map', self.reveal)
        self.assertIn('sequence(0.02, ...nodes.map', self.reveal)
        self.assertIn('pills[i].scale(1.15, 10 / 60, easeOutBack)', self.reveal)

        # S5 logo mask draw-on: right-anchored cover rect shrinking to 0 over the lockup
        self.assertRegex(self.reveal, r'<Rect\s+ref=\{wipe\}[^>]*offset=\{\[1,\s*0\]\}')
        self.assertIn('wipe().width(0, 0.6, easeOutCubic)', self.reveal)

    # --- Fix 4: list SFX uses one rising arpeggio at -6 dB vs old per-item ticks (-26 dB -> -32 dB)
    @unittest.skip('superseded by beat map v3.2: the loop list moved out of the reveal into the B9 S4 shot; entrances/exits now use kit.tsx helpers, covered by test_reveal_motion.py')
    def test_fix4_single_rising_arpeggio_minus_6db_no_ticks(self):
        events = self.sfx['events']
        ticks = [e for e in events if e.get('kind') == 'tick']
        arps = [e for e in events if e.get('kind') == 'arpeggio']
        self.assertEqual(ticks, [], 'per-item ticks must be replaced by one rising arpeggio')
        self.assertEqual(len(arps), 1, 'expected exactly one arpeggio event for the loop list')
        self.assertLessEqual(arps[0]['gain_db'], -32, 'arpeggio must be at least -6 dB below the old -26 dB ticks')
        self.assertGreater(arps[0].get('step', 0), 0)
        # Verify <= 3 SFX in any 5 s window
        ts = sorted(e['t'] for e in events)
        for t in ts:
            in_win = sum(1 for x in ts if t <= x < t + 5.0)
            self.assertLessEqual(in_win, 3)

    # --- Fix 5: pill text "for your coding agents", keyword-vs-spoken facts gate, 6-10 frame S5 exit
    def test_fix5_coding_agents_pill_and_duration(self):
        texts = [k['text'] for k in self.shot['keywords']]
        self.assertIn('for your coding agents', texts)
        self.assertNotIn('for your agents', texts)

        # Verify resolved cue durations pass qa_g2 minimum duration (>= 1.0 + 0.3 * word_count)
        t0_abs = self.cues['t0']
        all_words = [
            {'w': w['w'], 's': t0_abs + w['s'], 'e': t0_abs + w['e']}
            for w in self.cues.get('context_words', []) + self.cues['words']
        ]
        for kw in self.shot['keywords']:
            s = _resolve_cue(all_words, kw['start_cue'])
            e = _resolve_cue(all_words, kw['end_cue'])
            dur = e - s
            min_dur = 1.0 + 0.3 * len(kw['text'].split())
            self.assertGreaterEqual(
                dur,
                min_dur - 1e-6,
                f"keyword {kw['text']!r} duration {dur:.2f}s < required {min_dur:.2f}s",
            )

    def test_fix5_keyword_facts_gate_in_qa_g2(self):
        self.assertIn("gate('keyword_facts_match_spoken_words'", self.qa)
        self.assertIn("cues.get('context_words', [])", self.qa)
        self.assertIn("(s.startswith(t) and len(t) > 3)", self.qa)

        # Mirror qa_g2 keyword facts matching logic on positive & negative cases
        toks = lambda s: [t.strip("'") for t in re.findall(r"[a-z0-9']+", s.lower()) if t.strip("'")]
        spoken = set(t for w in self.cues['words'] + self.cues.get('context_words', []) for t in toks(w['w']))
        stop = {'a', 'an', 'the', 'for', 'your', 'my', 'our', 'to', 'of', 'in', 'on', 'and', 'is', 'it', 'with'}

        def missing_tokens(text):
            return [
                t for t in toks(text)
                if t not in stop
                and not any(s == t or (s.startswith(t) and len(t) > 3) or (t.startswith(s) and len(s) > 3) for s in spoken)
            ]

        for kw in self.shot['keywords']:
            self.assertEqual(missing_tokens(kw['text']), [], f"spoken check failed for {kw['text']!r}")
        self.assertEqual(missing_tokens('zero-shot'), ['zero', 'shot'])
        # Short unspoken prefix must not falsely match "coding"
        self.assertEqual(missing_tokens('co'), ['co'])

    def test_fix5_s5_exit_transition_6_to_10_frames(self):
        m_out = re.search(r's5\(\)\.opacity\(0,\s*(\d+)\s*/\s*60\)', self.reveal)
        m_in = re.search(r's2\(\)\.opacity\(1,\s*(\d+)\s*/\s*60\)', self.reveal)
        self.assertIsNotNone(m_out, 'missing frame-based fade out of S5')
        self.assertIsNotNone(m_in, 'missing frame-based fade into S2')
        f_out, f_in = int(m_out.group(1)), int(m_in.group(1))
        self.assertTrue(6 <= f_out <= 10, f'S5 fade-out is {f_out} frames, expected 6-10')
        self.assertTrue(6 <= f_in <= 10, f'S2 fade-in is {f_in} frames, expected 6-10')

    # --- Guardrails: no hex colour literals in scene code, no /tmp paths
    def test_guardrails_no_hex_literals_or_tmp_paths(self):
        hex_re = re.compile(r'#[0-9a-fA-F]{3,8}\b')
        self.assertIsNone(hex_re.search(self.kit), 'kit.tsx must read colours from brand-kit.json')
        self.assertIsNone(hex_re.search(self.reveal), 'reveal.tsx must read colours from brand-kit.json')
        for name, txt in (
            ('kit.tsx', self.kit),
            ('reveal.tsx', self.reveal),
            ('reveal.json', REVEAL_SHOT.read_text(encoding='utf-8')),
            ('reveal.sfx.json', REVEAL_SFX.read_text(encoding='utf-8')),
            ('qa_g2.py', self.qa),
        ):
            self.assertNotIn('/tmp', txt, f'{name} must not reference /tmp')


if __name__ == '__main__':
    unittest.main()
