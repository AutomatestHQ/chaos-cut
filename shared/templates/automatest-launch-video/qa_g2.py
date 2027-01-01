#!/usr/bin/env python3
"""G2 QA pack for a 16:9 launch-video animatic (any duration: every time limit is derived from the shot).
Writes <out>/REPORT.md + report.json + contact sheet. Exit code 0 = all gates PASS, 1 = any FAIL.

Gates:
 stream: 1920x1080, 60 fps CFR, frame count == layout frames, A/V drift <= 40 ms, audio not trimmed by the mux,
         voice untouched (offset <= 10 ms vs the source excerpt)
 audio:  loudness and true peak from shared/house-standards.json (WAV and MP4), music >= 15 LU under voice, <= 3 SFX per 5 s
 text:   keywords <= 5 words and long enough, measured glyph cap height (kit fontSize >= 40 px and rendered >= 0.68 * 40 px),
         contrast >= 4.5:1 (pairs from brand-kit.json), keyword facts (every keyword content word is spoken in the shot),
         front-pass bottom margin >= 96 px
 motion: unique avatar frames, near-static gate on the GRAPHICS-ONLY pass (freezedetect n=0.001: no frozen span > 1.5 s,
         frozen total <= 3 % of the shot)
 plan (from layout.json + cues.json): states tile the shot, layout-only event gap <= 10 s (state changes, keyword in/out,
         inserts in/out), state change at least every 8 s, presenter on screen >= 55 %, hosting (S1+S2) >= 40 %,
         S1 <= 35 %, full-bleed >= 25 % (pacing_gates: false allowed only with excerpt: true, refused under --full-render)
 determinism: Motion Canvas back AND front passes, full render vs a second render, and full render vs chunk renders
 assets: official logo hash, flat logo check (no filters/shadow/glow on lockup nodes or SVG filter/feGaussianBlur), licence log
 provenance: not a gate (owner decision 2026-12-15 09:52); a --provenance-report JSON is printed for information only.
"""
import argparse, json, math, os, subprocess, hashlib, glob, re, sys
import xml.etree.ElementTree as ET
import numpy as np
try:
    import cv2
except ImportError:
    cv2 = None
    from PIL import Image, ImageDraw
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'scripts'))
import house_standards  # noqa: E402
LUFS = float(house_standards.get('loudness.integrated_lufs')); TP_MAX = float(house_standards.get('loudness.true_peak_max_dbtp'))
SR = int(house_standards.get('qa_thresholds.audio_sample_rate_hz'))
DEFAULT_BRAND_KIT = os.path.join(HERE, 'brand-kit.json')
DEFAULT_KIT_SOURCE = os.path.join(HERE, 'mc-launch', 'src', 'scenes', 'kit.tsx')
DEFAULT_REVEAL_SOURCE = os.path.join(HERE, 'mc-launch', 'src', 'scenes', 'reveal.tsx')


def run(c):
    return subprocess.run(c, capture_output=True, text=True)


_EBUR128_NUM = r'[+-]?(?:\d+(?:\.\d+)?|inf|nan)'
_EBUR128_I_LINE_RE = re.compile(rf'(?im)^\s*I:\s*({_EBUR128_NUM})\s*LUFS\b')
_EBUR128_I_ANY_RE = re.compile(rf'(?i)\bI:\s*({_EBUR128_NUM})\s*LUFS\b')
_EBUR128_PEAK_LINE_RE = re.compile(rf'(?im)^\s*Peak:\s*({_EBUR128_NUM})\s*dBFS\b')
_EBUR128_PEAK_ANY_RE = re.compile(rf'(?i)\bPeak:\s*({_EBUR128_NUM})\s*dBFS\b')


def lufs(p):
    proc = run(['ffmpeg', '-nostdin', '-nostats', '-i', p, '-filter_complex', 'ebur128=peak=true', '-f', 'null', '-'])
    e = proc.stderr or ''
    if proc.returncode != 0:
        raise RuntimeError(f'ffmpeg ebur128 failed for {p} (rc={proc.returncode}): {e.strip()[-300:]}')
    i_hits = _EBUR128_I_LINE_RE.findall(e) or _EBUR128_I_ANY_RE.findall(e)
    tp_hits = _EBUR128_PEAK_LINE_RE.findall(e) or _EBUR128_PEAK_ANY_RE.findall(e)
    if not i_hits or not tp_hits:
        raise RuntimeError(f'ffmpeg ebur128 output missing I/Peak for {p}: {e.strip()[-300:]}')
    I = float(i_hits[-1])
    TP = float(tp_hits[-1])
    return I, TP


def check_loudness_and_peak(mix_path, mp4_path=None, lufs_target=LUFS, tp_max=TP_MAX):
    Iw, Tw = lufs(mix_path)
    Im, Tm = lufs(mp4_path) if mp4_path is not None else (Iw, Tw)
    return {
        'mix_wav': (Iw, Tw),
        'mp4': (Im, Tm),
        'loudness_wav_ok': math.isfinite(Iw) and abs(Iw - lufs_target) <= 0.5,
        'loudness_mp4_ok': math.isfinite(Im) and abs(Im - lufs_target) <= 0.5,
        'true_peak_ok': (not math.isnan(Tw)) and (not math.isnan(Tm)) and Tw <= tp_max and Tm <= tp_max,
    }


def check_sfx_density(spec, dur):
    ev = sorted(e['t'] for e in spec.get('events', []))
    mx = max(sum(1 for t in ev if s <= t < s + 5) for s in np.arange(0, max(dur - 5, 0) + 0.05, 0.05)) if ev else 0
    return mx <= 3, f'max {mx} in any 5 s window', mx


def check_keywords_words_and_duration(kw):
    bad = [k['text'] for k in kw if len(k['text'].split()) > 5 or (k['end'] - k['start']) < 1.0 + 0.3 * len(k['text'].split()) - 1e-6]
    val = {k['text']: round(k['end'] - k['start'], 2) for k in kw} if not bad else bad
    return not bad, val


def lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def cr(f, b):
    L1, L2 = sorted([lum(f), lum(b)], reverse=True)
    return (L1 + 0.05) / (L2 + 0.05)


def check_brand_contrast(brand_kit):
    if isinstance(brand_kit, (str, os.PathLike)):
        with open(brand_kit, encoding='utf-8') as fh:
            bk = json.load(fh)
    else:
        bk = brand_kit
    tok = lambda t: bk[t.split('.')[0]][t.split('.')[1]]
    crs = {k: round(cr(tok(p[0]), tok(p[1])), 2) for k, p in bk['contrast_pairs'].items()}
    return bool(crs) and min(crs.values()) >= 4.5, crs


def _read_png_rgba(path):
    if cv2 is not None:
        arr = cv2.imread(path, cv2.IMREAD_UNCHANGED)
        if arr is None:
            return None
        if arr.ndim == 3 and arr.shape[2] == 4:
            return cv2.cvtColor(arr, cv2.COLOR_BGRA2RGBA)
        if arr.ndim == 3 and arr.shape[2] == 3:
            return cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)
        return arr
    try:
        with Image.open(path) as im:
            arr = np.asarray(im)
        return arr
    except Exception:
        return None


def parse_keyword_pill_font_size(kit_path):
    if not kit_path or not os.path.exists(kit_path):
        return None
    with open(kit_path, encoding='utf-8') as fh:
        src = fh.read()
    m_fn = re.search(r'function\s+keywordPill\b[\s\S]*?(?=\nexport\s+|\Z)', src)
    if not m_fn:
        return None
    m_sz = re.search(r'\bfontSize\s*(?:=\s*\{|\s*:\s*)\s*(\d+(?:\.\d+)?)', m_fn.group(0))
    return float(m_sz.group(1)) if m_sz else None


def _connected_component_boxes(mask):
    """Return list of (min_y, max_y, min_x, max_x, area) for 8-connected components in a 2D bool mask."""
    h, _ = mask.shape
    parent = []
    boxes = []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra == rb:
            return ra
        parent[rb] = ra
        ba, bb = boxes[ra], boxes[rb]
        if bb[0] < ba[0]: ba[0] = bb[0]
        if bb[1] > ba[1]: ba[1] = bb[1]
        if bb[2] < ba[2]: ba[2] = bb[2]
        if bb[3] > ba[3]: ba[3] = bb[3]
        ba[4] += bb[4]
        return ra

    prev_runs = []
    for y in range(h):
        row = mask[y]
        if not row.any():
            prev_runs = []
            continue
        diff = np.diff(np.concatenate(([False], row, [False])).astype(np.int8))
        starts = np.flatnonzero(diff == 1)
        ends = np.flatnonzero(diff == -1) - 1
        cur_runs = []
        j = 0
        n_prev = len(prev_runs)
        for x0, x1 in zip(starts.tolist(), ends.tolist()):
            cid = len(parent)
            parent.append(cid)
            boxes.append([y, y, x0, x1, x1 - x0 + 1])
            while j < n_prev and prev_runs[j][1] < x0 - 1:
                j += 1
            k = j
            while k < n_prev and prev_runs[k][0] <= x1 + 1:
                cid = union(cid, prev_runs[k][2])
                k += 1
            cur_runs.append((x0, x1, cid))
        prev_runs = cur_runs
    roots = {find(i) for i in range(len(parent))}
    return [tuple(boxes[r]) for r in roots]


def measure_front_pass_glyph_height(im):
    """Measure tallest connected glyph pixel height inside a front-pass keyword pill box."""
    if im is None or im.ndim < 3 or im.shape[2] < 3:
        return 0
    al = im[..., 3] if im.shape[2] == 4 else np.full(im.shape[:2], 255, np.uint8)
    rgb = im[..., :3].astype(np.float32)
    opaque = al > 32
    if not opaque.any():
        return 0
    rows = np.where(opaque.any(1))[0]
    cols = np.where(opaque.any(0))[0]
    r0, r1, c0, c1 = int(rows[0]), int(rows[-1]), int(cols[0]), int(cols[-1])
    bh, bw = r1 - r0 + 1, c1 - c0 + 1
    fill_ratio = float(opaque[r0:r1 + 1, c0:c1 + 1].mean())
    if fill_ratio > 0.5 and bh > 12 and bw > 12:
        inset = min(5, max(2, min(bh, bw) // 10))
        sub_rgb = rgb[r0 + inset:r1 + 1 - inset, c0 + inset:c1 + 1 - inset]
        sub_al = al[r0 + inset:r1 + 1 - inset, c0 + inset:c1 + 1 - inset]
        op_sub = sub_al > 128
        if not op_sub.any():
            return 0
        bg_rgb = np.median(sub_rgb[op_sub], axis=0)
        dist = np.max(np.abs(sub_rgb - bg_rgb), axis=2)
        text_mask = op_sub & (dist > 80.0)
    else:
        text_mask = al[r0:r1 + 1, c0:c1 + 1] > 128
    if not text_mask.any():
        return 0
    comps = _connected_component_boxes(text_mask)
    mw = text_mask.shape[1]
    heights = []
    for y0, y1, x0, x1, area in comps:
        ch = y1 - y0 + 1
        cw = x1 - x0 + 1
        if area < 4:
            continue
        if cw > 0.8 * mw and cw > 6 * ch:
            continue
        heights.append(ch)
    return max(heights, default=0)


def check_duration_matches_plan(video_dur, plan_dur, fps):
    err = abs(float(video_dur) - float(plan_dur))
    limit = 1.0 / float(fps)
    ok = err <= limit + 1e-6
    return ok, f'video {float(video_dur):.4f} s vs director plan {float(plan_dur):.4f} s (diff {err * 1000:.2f} ms, limit {limit * 1000:.2f} ms)'


def check_keyword_pill_margins(kw, front_pngs, fps, min_left=48, min_bottom=96):
    if not kw:
        return True, 'no keywords in shot'
    if not front_pngs:
        return False, 'no front-pass PNGs to measure'
    cache = {}
    parts = []
    all_ok = True
    for k in kw:
        f0 = max(0, int(np.ceil(k['start'] * fps)))
        f1 = min(len(front_pngs) - 1, int(np.floor(k['end'] * fps)))
        if f1 < f0:
            mid = max(0, min(len(front_pngs) - 1, int(round(((k['start'] + k['end']) / 2.0) * fps))))
            f0 = f1 = mid
        min_l = None
        min_b = None
        err = None
        for fi in range(f0, f1 + 1):
            p = front_pngs[fi]
            with open(p, 'rb') as fh:
                h = hashlib.sha256(fh.read()).hexdigest()
            if h not in cache:
                im = _read_png_rgba(p)
                if im is None:
                    cache[h] = ('err', os.path.basename(p))
                else:
                    al = im[..., 3] if im.ndim == 3 and im.shape[2] == 4 else np.full(im.shape[:2], 255, np.uint8)
                    rows = np.where((al > 32).any(1))[0]
                    cols = np.where((al > 32).any(0))[0]
                    cache[h] = (
                        int(cols[0]) if len(cols) else None,
                        (im.shape[0] - 1 - int(rows[-1])) if len(rows) else None,
                    )
            entry = cache[h]
            if entry[0] == 'err':
                err = f'unreadable {entry[1]}'
                break
            c0, bmarg = entry
            if c0 is not None:
                min_l = c0 if min_l is None else min(min_l, c0)
            if bmarg is not None:
                min_b = bmarg if min_b is None else min(min_b, bmarg)
        if err is not None:
            all_ok = False
            parts.append(f"{k['text']}: {err}")
        elif min_l is None or min_b is None:
            all_ok = False
            parts.append(f"{k['text']}: no visible pill pixels in f{f0}..f{f1}")
        else:
            pill_ok = (min_l >= min_left) and (min_b >= min_bottom)
            if not pill_ok:
                all_ok = False
            parts.append(f"{k['text']}: left={min_l}px bottom={min_b}px")
    return all_ok, '; '.join(parts) + f' (limits left>={min_left}px, bottom>={min_bottom}px)'


def check_keyword_glyphs(kw, front_pngs, fps, kit_path=DEFAULT_KIT_SOURCE, min_font_px=40.0, cap_ratio=0.68):
    kit_px = parse_keyword_pill_font_size(kit_path)
    min_glyph_px = cap_ratio * min_font_px
    kit_ok = kit_px is not None and kit_px >= min_font_px
    if not kw:
        return kit_ok, f'kit fontSize={kit_px} px (no keywords in shot)'
    if not front_pngs:
        return False, f'kit fontSize={kit_px} px, no front-pass PNGs to measure'
    measured = []
    errors = []
    for k in kw:
        mid_t = (k['start'] + k['end']) / 2.0
        mid_f = max(0, min(len(front_pngs) - 1, int(round(mid_t * fps))))
        im = _read_png_rgba(front_pngs[mid_f])
        if im is None:
            errors.append(f"{k['text']}@f{mid_f}: unreadable")
            continue
        gh = measure_front_pass_glyph_height(im)
        measured.append((k['text'], mid_f, gh))
    measured_ok = (not errors) and bool(measured) and all(gh >= min_glyph_px for _, _, gh in measured)
    ok = kit_ok and measured_ok
    detail = f'kit fontSize={kit_px} px (>= {min_font_px:g}), measured=' + ', '.join(f"{t}@f{f}:{gh}px" for t, f, gh in measured)
    if errors:
        detail += '; errors=' + ', '.join(errors)
    detail += f' (min glyph {min_glyph_px:.1f} px)'
    return ok, detail


def check_logo_flat_no_glow(logo_svg_path, reveal_tsx_path=DEFAULT_REVEAL_SOURCE):
    svg_issues = []
    if not logo_svg_path or not os.path.exists(logo_svg_path):
        svg_issues.append('missing SVG file')
    else:
        try:
            tree = ET.parse(logo_svg_path)
            for elem in tree.getroot().iter():
                tag = elem.tag.split('}')[-1].lower()
                if tag == 'filter' or tag == 'fegaussianblur' or tag.startswith('fe'):
                    svg_issues.append(f'SVG element <{tag}>')
                for attr_k, attr_v in elem.attrib.items():
                    ak = attr_k.split('}')[-1].lower()
                    if ak == 'filter':
                        svg_issues.append(f'SVG filter attr on <{tag}>')
                    if ak == 'style' and any(tok in attr_v.lower() for tok in ('filter', 'drop-shadow', 'blur(')):
                        svg_issues.append(f'SVG style filter on <{tag}>')
        except Exception as exc:
            svg_issues.append(f'invalid SVG ({type(exc).__name__}: {exc})')

    scene_issues = []
    if not reveal_tsx_path or not os.path.exists(reveal_tsx_path):
        scene_issues.append('missing reveal scene source')
    else:
        with open(reveal_tsx_path, encoding='utf-8') as fh:
            src = fh.read()
        forbidden_re = re.compile(r'\b(filters|shadowBlur|shadowColor|shadowOffset\w*|glow|dropShadow)\b', re.I)
        img_tags = [m.group(0) for m in re.finditer(r'<Img\b[^>]*>', src) if re.search(r'lockup|ref=\{lock\}', m.group(0), re.I)]
        if not img_tags:
            scene_issues.append('lockup <Img> node not found in reveal scene')
        node_tags = [m.group(0) for m in re.finditer(r'<Node\b[^>]*>', src) if re.search(r'ref=\{(?:revealMask|s5)\}', m.group(0))]
        for tag_src in img_tags + node_tags:
            hits = forbidden_re.findall(tag_src)
            if hits:
                scene_issues.append('lockup node prop(s): ' + ', '.join(sorted(set(hits))))
        for m in re.finditer(r'\b(?:lock|revealMask|s5)\(\)\s*\.\s*(filters|shadow\w*|glow\w*)\s*\(', src, re.I):
            scene_issues.append(f'lockup call .{m.group(1)}()')

    issues = svg_issues + scene_issues
    if not issues:
        return True, 'flat SVG (no filter/feGaussianBlur) and reveal lockup nodes have no filter/shadow/glow props'
    return False, '; '.join(issues)


def check_plan_gates(L, cues, fps, director_report_path='', full_render=False):
    N = len(L)
    DUR = N / fps
    kw = cues.get('keywords', [])
    ins_list = cues.get('inserts', [])
    spans = []
    for fr in L:
        if not spans or spans[-1][0] != fr['state_id']:
            spans.append([fr['state_id'], fr['state'], fr['f'], fr['f']])
        spans[-1][3] = fr['f']
    st_len = max(((e - s + 1) / fps for _, _, s, e in spans), default=0.0)
    events = sorted(set(
        [0.0, DUR]
        + [s / fps for _, _, s, _ in spans]
        + [round(k['start'], 3) for k in kw if 0.0 <= k['start'] <= DUR]
        + [round(k['end'], 3) for k in kw if 0.0 <= k['end'] <= DUR]
        + [round(ins['start'], 3) for ins in ins_list if 0.0 <= ins['start'] <= DUR]
        + [round(ins['end'], 3) for ins in ins_list if 0.0 <= ins['end'] <= DUR]
    ))
    ev_gap = max((b - x for x, b in zip(events, events[1:])), default=0.0)
    pres = sum(1 for fr in L if fr['visible']) / N if N else 0.0
    hosting = sum(1 for fr in L if fr['state'] in ('S1', 'S2')) / N if N else 0.0
    s1_share = sum(1 for fr in L if fr['state'] == 'S1') / N if N else 0.0
    full = sum(1 for fr in L if fr['state'] in ('S0', 'S3', 'S5')) / N if N else 0.0

    dr_data = None
    if director_report_path and os.path.exists(director_report_path):
        with open(director_report_path, encoding='utf-8') as fh:
            dr_data = json.load(fh)
    pacing_opt_out = False
    is_excerpt = False
    if dr_data is not None:
        if 'pacing_gates' in dr_data:
            pacing_opt_out = not bool(dr_data['pacing_gates'])
        elif 'style-frame excerpt' in json.dumps(dr_data):
            pacing_opt_out = True
            is_excerpt = True
        if 'excerpt' in dr_data:
            is_excerpt = bool(dr_data['excerpt'])
    if 'pacing_gates' in cues:
        pacing_opt_out = pacing_opt_out or (not bool(cues['pacing_gates']))
    if 'excerpt' in cues:
        is_excerpt = is_excerpt or bool(cues['excerpt'])

    plan_gates = {}
    if full_render:
        if pacing_opt_out or is_excerpt:
            plan_gates['pacing_override_only_for_excerpts'] = (
                False,
                f'refused under --full-render (pacing_gates={not pacing_opt_out}, excerpt={is_excerpt})',
            )
        else:
            plan_gates['pacing_override_only_for_excerpts'] = (True, 'full-render: pacing gates active')
        PACING = True
    else:
        if pacing_opt_out and not is_excerpt:
            plan_gates['pacing_override_only_for_excerpts'] = (False, 'pacing_gates: false requires "excerpt": true')
            PACING = True
        elif pacing_opt_out and is_excerpt:
            plan_gates['pacing_override_only_for_excerpts'] = (True, 'style-frame excerpt (pacing_gates: false, excerpt: true)')
            PACING = False
        else:
            plan_gates['pacing_override_only_for_excerpts'] = (True, 'pacing gates active')
            PACING = True

    tag = '' if PACING else ' (style-frame excerpt: pacing gates not applied)'
    return {
        'layout_frames_contiguous': (len(L) == N and all(fr['f'] == i for i, fr in enumerate(L)), f'{len(L)} frames'),
        'layout_event_gap_le_10s': (ev_gap <= 10.0, f'max gap {ev_gap:.2f} s between layout events (state changes, keyword in/out, inserts in/out)'),
        'pacing_override_only_for_excerpts': plan_gates['pacing_override_only_for_excerpts'],
        'state_change_at_least_every_8s': (st_len <= 8.0 or not PACING, f'longest state {st_len:.2f} s' + tag),
        'presenter_on_screen_ge_55pct': (pres >= 0.55 or not PACING, f'{pres*100:.1f} %' + tag),
        'hosting_ge_40pct': (hosting >= 0.40 or not PACING, f'{hosting*100:.1f} %' + tag),
        's1_le_35pct': (s1_share <= 0.35 or not PACING, f'{s1_share*100:.1f} %' + tag),
        'full_bleed_ge_25pct': (full >= 0.25 or not PACING, f'{full*100:.1f} %' + tag),
    }


def _resolve_mouth_box(pkg_arg):
    default_box, default_canvas = [836, 744, 1096, 896], (1800, 1440)
    if not pkg_arg:
        return default_box, default_canvas, None
    pkg_dir = os.path.dirname(os.path.abspath(pkg_arg)) if os.path.isfile(pkg_arg) else pkg_arg
    char_json = pkg_arg if os.path.isfile(pkg_arg) else os.path.join(pkg_dir, 'character.json')
    canvas = default_canvas
    if os.path.isfile(char_json):
        try:
            with open(char_json) as cf:
                cj = json.load(cf)
            if isinstance(cj.get('canvas'), dict):
                canvas = (int(cj['canvas']['width']), int(cj['canvas']['height']))
            if isinstance(cj.get('mouth_box'), (list, tuple)) and len(cj['mouth_box']) == 4:
                return [int(v) for v in cj['mouth_box']], canvas, None
            mm = cj.get('masks', {}).get('mouth') if isinstance(cj.get('masks'), dict) else None
            if mm:
                im = _read_png_rgba(os.path.join(pkg_dir, mm))
                if im is not None:
                    mask = (im[..., 3] > 0) if (im.ndim == 3 and im.shape[2] == 4) else ((im.max(2) if im.ndim == 3 else im) > 0)
                    ys, xs = np.where(mask)
                    if len(xs):
                        return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1], (im.shape[1], im.shape[0]), None
        except Exception as exc:
            return None, None, f'unreadable avatar package character.json ({type(exc).__name__}: {exc})'
    mask_paths = sorted(glob.glob(os.path.join(pkg_dir, 'masks', '*mouth*.png')))
    if mask_paths:
        im = _read_png_rgba(mask_paths[0])
        if im is not None:
            mask = (im[..., 3] > 0) if (im.ndim == 3 and im.shape[2] == 4) else ((im.max(2) if im.ndim == 3 else im) > 0)
            ys, xs = np.where(mask)
            if len(xs):
                return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1], (im.shape[1], im.shape[0]), None
    return None, None, f'missing mouth_box in {pkg_arg} (expected character.json or masks/*mouth*.png)'


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ('video', 'mix', 'voice', 'source_voice', 'layout', 'cues', 'sfx_spec', 'back_a', 'back_b', 'front_a', 'front_b', 'gfx', 'logo', 'logo_sums', 'licences', 'out'):
        ap.add_argument('--' + k.replace('_', '-'), required=True)
    ap.add_argument('--back-chunks', nargs='*', default=[]); ap.add_argument('--front-chunks', nargs='*', default=[])
    ap.add_argument('--provenance-report', default='', help='optional JSON from hidden_markers.py report; printed for information, never a gate')
    ap.add_argument('--director-report', default='')
    ap.add_argument('--avatar-pkg', default='', help='avatar package dir (reads character.json mouth_box or masks/*mouth*.png; defaults to locked anime-presenter-v4 box)')
    ap.add_argument('--brand-kit', default=DEFAULT_BRAND_KIT)
    ap.add_argument('--kit-source', default=DEFAULT_KIT_SOURCE)
    ap.add_argument('--reveal-source', default=DEFAULT_REVEAL_SOURCE)
    ap.add_argument('--full-render', action='store_true', help='refuse pacing_gates=false or excerpt=true')
    ap.add_argument('--t0', type=float, required=True)
    a = ap.parse_args(argv); os.makedirs(a.out, exist_ok=True)
    R = {}; G = {}
    def gate(name, ok, val): G[name] = {'pass': bool(ok), 'value': val}
    LAY = json.load(open(a.layout)); L = LAY['frames']; FPS = LAY['fps']; N = len(L); DUR = N / FPS
    cues = json.load(open(a.cues))
    # --- stream / fps / CFR / drift
    pr = json.loads(run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', a.video]).stdout)
    v = [s for s in pr['streams'] if s['codec_type'] == 'video'][0]; au = [s for s in pr['streams'] if s['codec_type'] == 'audio'][0]
    pts = [float(x) for x in run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'packet=pts_time', '-of', 'csv=p=0', a.video]).stdout.split() if x]
    pts.sort(); d = np.diff(pts)
    gate('resolution_1920x1080', (v['width'], v['height']) == (1920, 1080), f"{v['width']}x{v['height']}")
    gate('fps_60_cfr', v['r_frame_rate'] == '60/1' and float(np.max(np.abs(d - 1 / FPS))) < 1e-3, f"{v['r_frame_rate']}, max dt err {float(np.max(np.abs(d - 1/FPS)))*1000:.3f} ms")
    gate('frame_count_equals_layout', len(pts) == N, f'{len(pts)} frames, layout {N} ({DUR:.3f} s)')
    plan_dur = float(LAY['t1']) - float(LAY['t0']) if ('t0' in LAY and 't1' in LAY) else DUR
    v_dur = float(v.get('duration', pr.get('format', {}).get('duration', 0.0)))
    dur_ok, dur_msg = check_duration_matches_plan(v_dur, plan_dur, FPS)
    gate('duration_matches_plan_le_1_frame', dur_ok, dur_msg)
    drift = abs(float(v.get('start_time', 0)) - float(au.get('start_time', 0))) + abs(float(v['duration']) - float(au['duration']))
    gate('av_drift_le_40ms', drift * 1000 <= 40, f'{drift*1000:.1f} ms (start + duration difference)')
    def wav_dur(p):
        return float(json.loads(run(['ffprobe', '-v', 'error', '-show_format', '-of', 'json', p]).stdout)['format']['duration'])
    mix_d = wav_dur(a.mix); au_d = float(au['duration'])
    gate('audio_not_trimmed_by_mux', abs(au_d - mix_d) <= 0.05 and abs(mix_d - DUR) <= 0.05, f'mix {mix_d:.3f} s, mp4 audio {au_d:.3f} s, video {DUR:.3f} s')
    # --- voice untouched: cross-correlate the mix with the source excerpt over +/-100 ms
    def pcm(p, sr=16000):
        return np.frombuffer(subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', p, '-ac', '1', '-ar', str(sr), '-f', 's16le', '-'], capture_output=True).stdout, np.int16).astype(np.float32)
    mv = pcm(a.video); sv = pcm(a.source_voice)
    max_lag = 1600  # +/-100 ms at 16 kHz (gate fails above 10 ms)
    n = min(len(mv), len(sv)) - 2 * max_lag
    if n > 1600:
        seg = sv[max_lag:max_lag + n].astype(np.float64)
        seg_c = seg - seg.mean()
        seg_norm = float(np.sqrt(np.dot(seg_c, seg_c)))
        ref = mv[:2 * max_lag + n].astype(np.float64)
        ref_c = ref - ref.mean()
        fl = 1 << (len(ref_c) + len(seg_c) - 1).bit_length()
        cc = np.fft.irfft(np.fft.rfft(ref_c, fl) * np.conj(np.fft.rfft(seg_c, fl)), fl)
        lags = np.arange(-max_lag, max_lag + 1)
        scores = cc[max_lag + lags]
        idx = int(np.argmax(scores))
        best = int(lags[idx])
        win = ref[max_lag + best:max_lag + best + n]
        win_c = win - win.mean()
        win_norm = float(np.sqrt(np.dot(win_c, win_c)))
        best_corr = float(np.dot(win_c, seg_c) / (win_norm * seg_norm)) if (win_norm > 1e-6 and seg_norm > 1e-6) else 0.0
        gate('voice_offset_le_10ms', best_corr >= 0.30 and abs(best) / 16 <= 10, f'{best/16:.2f} ms (corr={best_corr:.3f})')
    else:
        gate('voice_offset_le_10ms', False, f'audio too short for +/-100 ms offset check (n={n})')
    # --- loudness
    loud = check_loudness_and_peak(a.mix, a.video)
    R['loud_mix_wav'] = loud['mix_wav']
    R['loud_mp4'] = loud['mp4']
    R['loud_voice_excerpt'] = lufs(a.voice)
    Iw, Tw = loud['mix_wav']; Im, Tm = loud['mp4']
    gate(f'loudness_wav_{LUFS:g}pm0.5', loud['loudness_wav_ok'], f'{Iw} LUFS')
    gate(f'loudness_mp4_{LUFS:g}pm0.5', loud['loudness_mp4_ok'], f'{Im} LUFS')
    gate(f'true_peak_le_{TP_MAX:g}', loud['true_peak_ok'], f'wav {Tw} / mp4 {Tm} dBTP')
    # music (pad) vs voice: render the pad alone from the spec, for the shot duration
    with open(a.sfx_spec, encoding='utf-8') as sf:
        spec = json.load(sf)
    pad_only = os.path.join(a.out, 'pad_only.json')
    with open(pad_only, 'w', encoding='utf-8') as pf:
        json.dump({'events': [], 'pad': spec.get('pad')}, pf)
    pad_wav = os.path.join(a.out, 'pad_only.wav')
    pad_proc = run([sys.executable, os.path.join(HERE, 'sfx.py'), '--spec', pad_only, '--dur', f'{DUR:.6f}', '--out', pad_wav])
    if pad_proc.returncode != 0 or not os.path.exists(pad_wav):
        raise RuntimeError(f'sfx.py failed rendering pad_only.wav (rc={pad_proc.returncode}): {(pad_proc.stderr or "").strip()[-300:]}')
    Ip, _ = lufs(pad_wav); Iv, _ = R['loud_voice_excerpt']
    music_gap = Iv - Ip
    music_ok = math.isfinite(Iv) and (Ip == float('-inf') or (math.isfinite(Ip) and music_gap >= 15))
    gap_str = f'{music_gap:.1f} LU' if math.isfinite(music_gap) else f'{music_gap} LU'
    gate('music_ge_15LU_under_voice', music_ok, f'voice {Iv} / pad {Ip} LUFS ({gap_str})')
    sfx_ok, sfx_msg, _ = check_sfx_density(spec, DUR)
    gate('sfx_le_3_per_5s', sfx_ok, sfx_msg)
    # --- text
    kw = cues['keywords']
    kw_ok, kw_val = check_keywords_words_and_duration(kw)
    gate('keywords_le5_words_and_duration', kw_ok, kw_val)
    front_pngs = sorted(glob.glob(os.path.join(a.front_a, '*.png')))[:N]
    glyph_ok, glyph_val = check_keyword_glyphs(kw, front_pngs, FPS, a.kit_source)
    gate('keyword_glyph_ge_40px', glyph_ok, glyph_val)
    toks = lambda s: [tok for tok in (p.strip('.,!?;:"\'()') for p in s.lower().replace('-', ' ').split()) if tok]
    spoken = set(t for w in cues['words'] + cues.get('context_words', [])
                 if w.get('e', 0.0) >= -3.0 - 1e-3 and w.get('s', 0.0) <= DUR + 1e-3
                 for t in toks(w['w']))
    STOP = {'a', 'an', 'the', 'for', 'your', 'my', 'our', 'to', 'of', 'in', 'on', 'and', 'is', 'it', 'with'}
    facts_bad = {}
    for k in kw:
        miss = [t for t in toks(k['text']) if t not in STOP and not any(s == t or (s.startswith(t) and len(t) > 3) or (t.startswith(s) and len(s) > 3) for s in spoken)]
        if miss: facts_bad[k['text']] = miss
    gate('keyword_facts_match_spoken_words', not facts_bad, facts_bad or 'every keyword content word is spoken in the shot (or within 3 s before it)')
    cr_ok, crs = check_brand_contrast(a.brand_kit)
    gate('contrast_ge_4.5', cr_ok, crs)
    # bottom margin: lowest opaque pixel of the front pass (keywords live there), every frame
    low = -1; left = 1920; right = -1; top = 1080; front_bad = None; _bounds_cache = {}
    if len(front_pngs) < N:
        front_bad = f'only {len(front_pngs)}/{N} front-pass PNGs'
    for p in front_pngs:
        with open(p, 'rb') as fh:
            h = hashlib.sha256(fh.read()).hexdigest()
        if h not in _bounds_cache:
            im = _read_png_rgba(p)
            if im is None:
                front_bad = f'unreadable front-pass PNG: {os.path.basename(p)}'
                break
            al = im[..., 3] if im.ndim == 3 and im.shape[2] == 4 else np.full(im.shape[:2], 255, np.uint8)
            rows = np.where((al > 32).any(1))[0]; cols = np.where((al > 32).any(0))[0]
            _bounds_cache[h] = (
                int(rows[0]) if len(rows) else None,
                int(rows[-1]) if len(rows) else None,
                int(cols[0]) if len(cols) else None,
                int(cols[-1]) if len(cols) else None,
            )
        r0, r1, c0, c1 = _bounds_cache[h]
        if r0 is not None:
            top = min(top, r0); low = max(low, r1)
        if c0 is not None:
            left = min(left, c0); right = max(right, c1)
    margin = 1080 - 1 - low if low >= 0 else 1080
    side_top = min(left, 1920 - 1 - right, top) if right >= 0 else 1080
    gate('front_bottom_margin_ge_96px', front_bad is None and margin >= 96, front_bad or f'lowest front-pass pixel row {low}, bottom margin {margin} px')
    gate('front_side_top_margin_ge_48px', front_bad is None and side_top >= 48, front_bad or f'left {left}, right margin {1920 - 1 - right}, top {top} px')
    pill_m_ok, pill_m_val = check_keyword_pill_margins(kw, front_pngs, FPS)
    gate('keyword_pill_margins_measured', front_bad is None and pill_m_ok, front_bad or pill_m_val)
    # --- avatar crop + no visible credit
    def _match_credit_score(patch_bgr, tmpl_bgr):
        if cv2 is not None:
            return float(cv2.matchTemplate(patch_bgr, tmpl_bgr, cv2.TM_CCOEFF_NORMED).max())
        I = patch_bgr.astype(np.float32); T = tmpl_bgr.astype(np.float32)
        H, W = I.shape[:2]; th, tw = T.shape[:2]
        if H < th or W < tw: return 0.0
        T0 = T - T.mean(); t_norm = float(np.sqrt(np.sum(T0 * T0)))
        if t_norm <= 1e-6: return 0.0
        oh, ow = H - th + 1, W - tw + 1
        fh = 1 << (H - 1).bit_length(); fw = 1 << (W - 1).bit_length()
        num = np.zeros((oh, ow), dtype=np.float64)
        for c in range(3):
            cc = np.fft.irfft2(np.fft.rfft2(I[..., c], (fh, fw)) * np.conj(np.fft.rfft2(T0[..., c], (fh, fw))), (fh, fw))
            num += cc[:oh, :ow]
        def _box_sum(a2):
            p = np.pad(a2, ((1, 0), (1, 0)), mode='constant').cumsum(0).cumsum(1)
            return p[th:, tw:] - p[:-th, tw:] - p[th:, :-tw] + p[:-th, :-tw]
        win_s = _box_sum(I.sum(axis=2, dtype=np.float64))
        win_sq = _box_sum(np.sum(I * I, axis=2, dtype=np.float64))
        var = np.maximum(win_sq - (win_s * win_s) / (th * tw * 3.0), 0.0)
        denom = np.sqrt(var) * t_norm
        return float(np.max(np.where(denom > 1e-6, num / denom, 0.0)))
    credit_path = os.path.join(HERE, 'qa', 'credit_template.png')
    if cv2 is not None:
        CREDIT_T = cv2.imread(credit_path)
    elif os.path.exists(credit_path):
        with Image.open(credit_path) as _cim:
            CREDIT_T = np.asarray(_cim.convert('RGB'))[..., ::-1].copy()
    else:
        CREDIT_T = None
    sample_indices = set(int(x) for x in np.linspace(0, max(N - 1, 0), 12).astype(int))
    sampled_frames = {}
    mouth_box, pkg_canvas, mouth_pkg_err = _resolve_mouth_box(a.avatar_pkg)
    if mouth_box is not None:
        pkg_w, pkg_h = pkg_canvas
        dmx0, dmy0 = max(0.0, mouth_box[0] - 12.0), max(0.0, mouth_box[1] - 12.0)
        dmx1, dmy1 = min(float(pkg_w), mouth_box[2] + 12.0), min(float(pkg_h), mouth_box[3] + 12.0)
    prev_av = None; dup_av = 0; vis_n = 0; credit_frames = []; _prev_patch = None; _prev_cscore = 0.0
    idle_run = 0; idle_run_start = 0; max_idle_run = 0; worst_idle_span = (0, 0)
    if cv2 is not None:
        cap = cv2.VideoCapture(a.video)
        def _iter_video_frames():
            for f in range(N):
                ok, fr = cap.read()
                if not ok: break
                yield f, fr
            cap.release()
    else:
        def _iter_video_frames():
            dec = subprocess.Popen(['ffmpeg', '-v', 'error', '-i', a.video, '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'], stdout=subprocess.PIPE)
            fsize = 1920 * 1080 * 3
            try:
                for f in range(N):
                    buf = dec.stdout.read(fsize)
                    if len(buf) < fsize: break
                    yield f, np.frombuffer(buf, np.uint8).reshape(1080, 1920, 3)
            finally:
                dec.stdout.close(); dec.wait()
    for f, fr in _iter_video_frames():
        if f in sample_indices:
            sampled_frames[f] = fr.copy()
        if CREDIT_T is not None:
            patch = fr[960:1080, 0:420]
            if _prev_patch is None or not np.array_equal(patch, _prev_patch):
                _prev_cscore = _match_credit_score(patch, CREDIT_T)
                _prev_patch = patch.copy()
            if _prev_cscore > 0.8: credit_frames.append(f)
        if L[f]['visible']:
            b = L[f]['box']; h = int(b['h']); w = int(h * 1.25); x0 = int(b['cx'] - w / 2); y0 = int(b['bottom'] - h)
            crop = fr[max(y0, 0):1080, max(x0, 0):min(x0 + w, 1920)]
            if prev_av is not None and prev_av.shape == crop.shape:
                diff_mask = np.abs(crop.astype(np.int16) - prev_av).max(2) > 2
                if int(diff_mask.sum()) < 20:
                    dup_av += 1
                if mouth_box is not None:
                    ox = max(x0, 0) - x0; oy = max(y0, 0) - y0
                    bh = min(crop.shape[0], max(0, h - oy))
                    non_mouth = diff_mask[:bh, :].copy()
                    lx0 = max(0, int(np.floor(dmx0 * w / pkg_w - ox)))
                    ly0 = max(0, int(np.floor(dmy0 * h / pkg_h - oy)))
                    lx1 = min(non_mouth.shape[1], int(np.ceil(dmx1 * w / pkg_w - ox)))
                    ly1 = min(non_mouth.shape[0], int(np.ceil(dmy1 * h / pkg_h - oy)))
                    if lx1 > lx0 and ly1 > ly0:
                        non_mouth[ly0:ly1, lx0:lx1] = False
                    if int(non_mouth.sum()) < 20:
                        if idle_run == 0:
                            idle_run_start = f - 1
                        idle_run += 1
                        if idle_run > max_idle_run:
                            max_idle_run = idle_run
                            worst_idle_span = (idle_run_start, f)
                    else:
                        idle_run = 0
            else:
                idle_run = 0
            prev_av = crop.astype(np.int16); vis_n += 1
        else:
            prev_av = None; idle_run = 0
    gate('no_visible_credit_pixels', not credit_frames, f'{len(credit_frames)} frames show the old credit pill' + (f' (first {credit_frames[:5]})' if credit_frames else ''))
    gate('avatar_unique_frames', dup_av == 0, f'{vis_n - dup_av}/{vis_n} unique consecutive avatar-crop frames')
    idle_limit = int(round(0.5 * FPS))
    gate(
        'avatar_idle_motion_outside_mouth',
        mouth_pkg_err is None and max_idle_run < idle_limit,
        mouth_pkg_err or (
            f'longest non-mouth static run {max_idle_run / FPS:.3f} s ({max_idle_run} frames, limit < 0.500 s; mouth_box={mouth_box} +12 px)'
            + (f' at f={worst_idle_span[0]}..{worst_idle_span[1]}' if max_idle_run > 0 else '')
        ),
    )
    # presenter inside the frame with side margins
    edge_bad = []
    for fr in L:
        if fr['visible'] and fr['box']:
            b = fr['box']; w = b['h'] * 1.25
            if b['cx'] - w / 2 < 0 or b['cx'] + w / 2 > 1920: edge_bad.append(fr['f'])
    gate('presenter_inside_frame', not edge_bad, f'{len(edge_bad)} frames with the presenter box outside the frame')
    # --- near-static gate on the graphics-only pass
    def freezes(path, noise='0.001', dmin=0.5):
        if not os.path.exists(path):
            return None
        p = run(['ffmpeg', '-v', 'info', '-nostats', '-i', path, '-vf', f'freezedetect=n={noise}:d={dmin}', '-map', '0:v', '-f', 'null', '-'])
        if p.returncode != 0:
            return None
        e = p.stderr
        st = [float(x) for x in re.findall(r'freeze_start: ([\d.]+)', e)]; en = [float(x) for x in re.findall(r'freeze_end: ([\d.]+)', e)]
        if len(en) < len(st): en.append(DUR)
        return [(s, t) for s, t in zip(st, en)]
    fz = freezes(a.gfx)
    if fz is None:
        gate('near_static_gfx_no_frozen_span_gt_1_5s', False, f'gfx pass missing or ffmpeg failed reading {os.path.basename(a.gfx)}')
        gate('near_static_gfx_frozen_total_le_3pct', False, f'gfx pass missing or ffmpeg failed reading {os.path.basename(a.gfx)}')
        R['gfx_freezes'] = None
    else:
        longest = max([t - s for s, t in fz] or [0.0]); total = sum(t - s for s, t in fz)
        gate('near_static_gfx_no_frozen_span_gt_1_5s', longest <= 1.5, f'longest frozen span {longest:.2f} s ({len(fz)} spans, freezedetect n=0.001)')
        gate('near_static_gfx_frozen_total_le_3pct', total <= 0.03 * DUR, f'frozen total {total:.2f} s = {100*total/DUR:.1f} % of {DUR:.2f} s')
        R['gfx_freezes'] = fz
    # --- plan gates from layout + cues
    for pname, (pok, pval) in check_plan_gates(L, cues, FPS, a.director_report, full_render=a.full_render).items():
        gate(pname, pok, pval)
    # --- determinism: both passes, full re-render and chunk renders
    def shas(dirp): return [hashlib.sha256(open(p, 'rb').read()).hexdigest() for p in sorted(glob.glob(dirp + '/*.png'))]
    for nm, pa, pb, chunks in (('back', a.back_a, a.back_b, a.back_chunks), ('front', a.front_a, a.front_b, a.front_chunks)):
        full_paths = sorted(glob.glob(pa + '/*.png'))
        full_names = [os.path.basename(p) for p in full_paths]
        sa, sb = [hashlib.sha256(open(p, 'rb').read()).hexdigest() for p in full_paths], shas(pb)
        gate(f'motion_canvas_{nm}_deterministic', sa == sb and len(sa) >= N, f'{len(sa)} vs {len(sb)} frames, identical={sa == sb}')
        if chunks:
            merged = {}; conflicts = []; chunk_counts = []   # chunk ranges are inclusive at the split, so the boundary frame appears twice: key by frame file name
            for cdir in chunks:
                cpaths = sorted(glob.glob(cdir + '/*.png'))
                chunk_counts.append(len(cpaths))
                for pth in cpaths:
                    bn = os.path.basename(pth)
                    h = hashlib.sha256(open(pth, 'rb').read()).hexdigest()
                    if bn in merged and merged[bn] != h:
                        conflicts.append(bn)
                    merged[bn] = h
            mnames = sorted(merged)
            sc = [merged[k] for k in mnames]
            chunk_ok = (len(sa) >= N and all(c > 0 for c in chunk_counts) and not conflicts
                        and len(sc) >= len(sa) and mnames[:len(sa)] == full_names and sc[:len(sa)] == sa)
            detail = f'chunks {chunk_counts} merged {len(sc)} vs full {len(sa)}, identical={sc[:len(sa)] == sa and mnames[:len(sa)] == full_names}'
            if conflicts: detail += f', boundary conflicts={conflicts[:5]}'
            gate(f'motion_canvas_{nm}_chunk_render_deterministic', chunk_ok, detail)
        else:
            gate(f'motion_canvas_{nm}_chunk_render_deterministic', False, 'no chunk renders given')
    # --- logo + licences
    sums = open(a.logo_sums).read(); lh = hashlib.sha256(open(a.logo, 'rb').read()).hexdigest()
    gate('official_logo_hash', lh in sums, lh[:16] + '...')
    logo_flat_ok, logo_flat_val = check_logo_flat_no_glow(a.logo, a.reveal_source)
    gate('logo_flat_no_glow', logo_flat_ok, logo_flat_val)
    gate('licence_log_present', os.path.getsize(a.licences) > 200, a.licences.split('/')[-1])
    # --- provenance stamp: informational only (owner decision 2026-12-15 09:52, pt167u); never a gate
    if a.provenance_report and os.path.exists(a.provenance_report):
        try:
            with open(a.provenance_report) as pf:
                print('provenance stamp (info):', json.dumps(json.load(pf))[:300])
        except Exception as exc:
            print(f'provenance stamp (info): unreadable report ({type(exc).__name__})')
    # contact sheet: 12 tiles spread over the shot
    tiles = []
    for f in np.linspace(0, N - 1, 12).astype(int):
        fr = sampled_frames.get(int(f))
        if fr is None: continue
        label = f'{a.t0 + f/FPS:.2f}s {L[f]["state"]}'
        if cv2 is not None:
            t = cv2.resize(fr, (384, 216)); cv2.putText(t, label, (6, 18), 0, 0.5, (0, 255, 255), 1); tiles.append(t)
        else:
            im = Image.fromarray(fr[..., ::-1]).resize((384, 216))
            ImageDraw.Draw(im).text((6, 6), label, fill=(255, 255, 0))
            tiles.append(np.asarray(im))
    if tiles:
        while len(tiles) % 4: tiles.append(np.zeros_like(tiles[0]))
        sheet = np.vstack([np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)])
        sheet_path = os.path.join(a.out, 'contact_sheet.jpg')
        if cv2 is not None:
            cv2.imwrite(sheet_path, sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
        else:
            Image.fromarray(sheet).save(sheet_path, quality=85)
    verdict = 'PASS' if all(g['pass'] for g in G.values()) else 'FAIL'
    json.dump({'gates': G, 'raw': R, 'verdict': verdict}, open(os.path.join(a.out, 'report.json'), 'w'), indent=1)
    shot_name = cues.get('id') or os.path.splitext(os.path.basename(a.video))[0]
    if shot_name.endswith('-unmarked'):
        shot_name = shot_name[:-len('-unmarked')]
    title_label = shot_name if shot_name.lower().endswith('shot') else f'{shot_name} shot'
    lines = [f'# QA report: {title_label}', '', f'Video: {os.path.basename(a.video)} ({DUR:.3f} s)', '', '| Gate | Result | Value |', '|---|---|---|']
    lines += [f"| {k} | {'PASS' if g['pass'] else 'FAIL'} | {g['value']} |" for k, g in G.items()] + ['', f'**Verdict: {verdict}**']
    open(os.path.join(a.out, 'REPORT.md'), 'w').write('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    sys.exit(0 if verdict == 'PASS' else 1)


if __name__ == '__main__':
    main()
