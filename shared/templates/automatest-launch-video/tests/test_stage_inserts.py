"""CPU-only static checks for AnimatedStage (stage.tsx) and video/still inserts (inserts.tsx)."""

import pathlib
import re
import unittest

T = pathlib.Path(__file__).resolve().parent.parent
SCENES = T / 'mc-launch' / 'src' / 'scenes'
KIT_TSX = SCENES / 'kit.tsx'
STAGE_TSX = SCENES / 'stage.tsx'
INSERTS_TSX = SCENES / 'inserts.tsx'
RUNBOOK_MD = T / 'RUNBOOK.md'


def _strip_comments(src: str) -> str:
    src = re.sub(r'/\*[\s\S]*?\*/', '', src)
    src = re.sub(r'//[^\n]*', '', src)
    return src


def _function_body(src: str, name: str) -> str:
    m = re.search(rf'export\s+function\s+{re.escape(name)}\s*\(', src)
    assert m is not None, f'export function {name} not found'
    brace = src.find('{', m.end())
    # Skip destructured parameter object braces until we reach the function body brace.
    depth_paren = 1
    i = m.end()
    while i < len(src) and depth_paren > 0:
        if src[i] == '(':
            depth_paren += 1
        elif src[i] == ')':
            depth_paren -= 1
        i += 1
    brace = src.find('{', i)
    assert brace != -1, f'body brace for {name} not found'
    depth = 0
    for j in range(brace, len(src)):
        if src[j] == '{':
            depth += 1
        elif src[j] == '}':
            depth -= 1
            if depth == 0:
                return src[brace : j + 1]
    raise AssertionError(f'unclosed body for {name}')


class TestStageAndInserts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kit = KIT_TSX.read_text(encoding='utf-8')
        cls.stage = STAGE_TSX.read_text(encoding='utf-8')
        cls.inserts = INSERTS_TSX.read_text(encoding='utf-8')
        cls.runbook = RUNBOOK_MD.read_text(encoding='utf-8')

    # --- Colour tokens & path hygiene ---
    def test_no_hex_or_literal_colours_in_scene_modules(self):
        hex_re = re.compile(r'#[0-9a-fA-F]{3,8}\b')
        rgb_re = re.compile(r'\b(?:rgba?|hsla?)\s*\(', re.IGNORECASE)
        for name, src in (
            ('kit.tsx', self.kit),
            ('stage.tsx', self.stage),
            ('inserts.tsx', self.inserts),
        ):
            code = _strip_comments(src)
            self.assertIsNone(hex_re.search(code), f'{name} contains a hex colour literal')
            self.assertIsNone(rgb_re.search(code), f'{name} contains an rgb/hsl colour literal')
            self.assertIn('THEME', code, f'{name} must read colours from THEME')

    def test_no_tmp_or_machine_home_paths(self):
        for name, txt in (
            ('kit.tsx', self.kit),
            ('stage.tsx', self.stage),
            ('inserts.tsx', self.inserts),
        ):
            self.assertNotIn('/tmp', txt, f'{name} must not reference /tmp')
        for name, txt in (
            ('kit.tsx', self.kit),
            ('stage.tsx', self.stage),
            ('inserts.tsx', self.inserts),
            ('RUNBOOK.md', self.runbook),
        ):
            self.assertNotRegex(txt, r'/' + r'home/[A-Za-z0-9._-]+', f'{name} must not contain machine home paths')

    def test_kit_keeps_existing_stage_intact(self):
        self.assertRegex(self.kit, r'export\s+function\s+Stage\s*\(')
        self.assertRegex(self.kit, r'export\s+const\s+isGfx\s*=')
        self.assertRegex(self.kit, r'export\s+function\s+useSceneTime\s*\(')

    # --- AnimatedStage (stage.tsx) ---
    def test_animated_stage_layers_and_specs(self):
        code = _strip_comments(self.stage)
        self.assertRegex(code, r'export\s+function\s+AnimatedStage\s*\(\s*\{\s*world\s*,\s*drift')

        # Brand gradient from THEME
        self.assertIn('THEME[world]', code)
        self.assertIn('th.bgTop', code)
        self.assertIn('th.bgBottom', code)
        self.assertIn('new Gradient', code)

        # Two-depth parallax grid: far grid 160 px period, 40 % opacity of near, half speed
        self.assertRegex(code, r'FAR_GRID_PERIOD\s*=\s*160\b')
        self.assertRegex(code, r'FAR_GRID_OPACITY\s*=\s*NEAR_GRID_OPACITY\s*\*\s*0\.4\b')
        self.assertRegex(code, r'FAR_GRID_SPEED\s*=\s*NEAR_GRID_SPEED\s*\*\s*0\.5\b')

        # 2-3 soft blurred light fields on 8-14 s Lissajous paths (sin + cos)
        self.assertIn('blur(', code)
        self.assertIn('Math.sin(', code)
        self.assertIn('Math.cos(', code)
        fields = re.findall(r'tx:\s*(\d+)\s*,\s*ty:\s*(\d+)', code)
        self.assertTrue(2 <= len(fields) <= 3, f'expected 2-3 light fields, found {len(fields)}')
        for tx_s, ty_s in fields:
            tx, ty = int(tx_s), int(ty_s)
            self.assertTrue(8 <= tx <= 14, f'light field tx={tx} outside 8-14 s')
            self.assertTrue(8 <= ty <= 14, f'light field ty={ty} outside 8-14 s')

        # Sparse upward particle flow (40-80 dots)
        m_count = re.search(r'PARTICLE_COUNT\s*=\s*(\d+)', code)
        self.assertIsNotNone(m_count, 'PARTICLE_COUNT constant missing')
        count = int(m_count.group(1))
        self.assertTrue(40 <= count <= 80, f'PARTICLE_COUNT={count} outside 40-80')
        self.assertIn('y0 - clock() * vy * driftScale', code)

    def test_animated_stage_reads_is_gfx_and_drift_and_gates_every_motion_term(self):
        code = _strip_comments(self.stage)
        body = _function_body(code, 'AnimatedStage')

        # Time-driven via useTime / useSceneTime
        self.assertIn('useTime()', body)
        self.assertIn('useSceneTime()', body)

        # Reads both isGfx() and drift prop into driftScale
        self.assertRegex(body, r'const\s+driftScale\s*=\s*isGfx\(\)\s*\?\s*0\s*:\s*\(drift\s*\?\?\s*1\)')

        # Every reactive motion expression reading clock() must multiply by driftScale
        motion_exprs = re.findall(r'\(\)\s*=>[^\n,}]+', body)
        clock_exprs = [e for e in motion_exprs if 'clock()' in e]
        self.assertGreaterEqual(len(clock_exprs), 8, f'expected >=8 time-driven motion terms, found {len(clock_exprs)}')
        for expr in clock_exprs:
            self.assertRegex(
                expr,
                r'clock\(\)[^;\n]*\*\s*driftScale|driftScale\s*\*[^;\n]*clock\(\)',
                f'motion term does not multiply by driftScale: {expr}',
            )

    def test_seeded_random_only_no_math_random(self):
        for name, src in (
            ('kit.tsx', self.kit),
            ('stage.tsx', self.stage),
            ('inserts.tsx', self.inserts),
        ):
            self.assertNotIn('Math.random', src, f'{name} must not call Math.random')

        code = _strip_comments(self.stage)
        calls = re.findall(r'useRandom\(([^)]*)\)', code)
        self.assertGreaterEqual(len(calls), 1, 'stage.tsx must use useRandom with a deterministic seed')
        for arg in calls:
            self.assertTrue(arg.strip(), 'useRandom() must receive an explicit seed argument')

    # --- FootageInsert & clipTime (inserts.tsx) ---
    def test_clip_time_and_footage_insert_enforce_3s_broll_cap(self):
        code = _strip_comments(self.inserts)
        self.assertRegex(code, r'export\s+const\s+MAX_FOOTAGE_SECONDS\s*=\s*3(?:\.0)?\b')

        clip_body = _function_body(code, 'clipTime')
        self.assertIn('MAX_FOOTAGE_SECONDS', clip_body)
        self.assertIn('throw new Error', clip_body)
        self.assertIn('duration <= 0', clip_body)

        footage_body = _function_body(code, 'FootageInsert')
        self.assertIn('clipTime(', footage_body)
        # panel-only: footage pixels are pasted frame-exactly by composite.py, never a Motion Canvas Video node
        self.assertNotIn('.play()', footage_body)
        self.assertNotIn('Video', code)
        # Rounded panel (radius 24) + 2 px THEME accent frame + optional fullBleed
        self.assertRegex(code, r'INSERT_PANEL_RADIUS\s*=\s*24\b')
        self.assertRegex(code, r'INSERT_FRAME_WIDTH\s*=\s*2\b')
        self.assertIn('fullBleed', footage_body)
        self.assertIn('stroke={th.accent}', footage_body)
        # the push (1.00 -> 1.04) is applied by composite.py; the constant stays exported for scenes that match it
        self.assertRegex(code, r'FOOTAGE_PUSH_END_SCALE\s*=\s*1\.04\b')

    # --- CaptureInsert & crop helpers (inserts.tsx) ---
    def test_capture_insert_speed_ramp_tag_and_broll_exemption(self):
        code = _strip_comments(self.inserts)
        cap_body = _function_body(code, 'CaptureInsert')

        # Exempt from 3.0 s B-roll rule
        self.assertNotIn('clipTime(', cap_body)
        self.assertNotIn('MAX_FOOTAGE_SECONDS', cap_body)

        # Rounded panel with soft drop shadow
        self.assertIn('shadowBlur=', cap_body)
        self.assertIn('shadowColor={th.bgBottom}', cap_body)
        self.assertIn('shadowOffset=', cap_body)

        # time-lapse is conformed frame-exactly by conform_insert.py; the panel discloses it when rate > 1
        self.assertNotIn('playbackRate', cap_body)
        self.assertNotIn('.play()', cap_body)
        self.assertIn('rate > 1 ?', cap_body)
        self.assertIn('disclosureTag', cap_body)

    def test_crop_helpers_in_inserts(self):
        code = _strip_comments(self.inserts)
        crop_body = _function_body(code, 'computeCropLayout')
        self.assertIn('crop.x + crop.width > sourceWidth', crop_body)
        self.assertIn('crop.y + crop.height > sourceHeight', crop_body)
        self.assertIn('offsetX:', crop_body)
        self.assertIn('offsetY:', crop_body)

        still_body = _function_body(code, 'CroppedStill')
        self.assertIn('computeCropLayout(', still_body)
        self.assertIn('<Img', still_body)
        self.assertIn('clip', still_body)

    # --- RUNBOOK.md ---
    def test_runbook_documents_backgrounds_and_inserts(self):
        self.assertIn('## Backgrounds and inserts', self.runbook)
        self.assertIn('AnimatedStage', self.runbook)
        self.assertIn('FootageInsert', self.runbook)
        self.assertIn('CaptureInsert', self.runbook)
        self.assertIn('clipTime', self.runbook)


if __name__ == '__main__':
    unittest.main()
