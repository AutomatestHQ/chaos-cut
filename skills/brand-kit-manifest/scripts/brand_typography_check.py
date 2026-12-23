#!/usr/bin/env python3
"""brand_typography_check.py KIT.json [KIT.json ...] [--root REPO]

Brand kit typography validator (owner 2026-12-12, house typography.*):
  - fonts.arabic, fonts.latin and fonts.mono are declared (Arabic is mandatory).
  - every declared family has a fonts.licences entry with a licence in typography.allowed_licences, a source, a font file
    and its licence text; the files exist and the licence text is an OFL/allowed licence.
  - fonts.arabic really shapes Arabic: Arabic letters plus the joined (initial/medial/final) presentation forms, and the
    init/medi/fina GSUB features.
  - fonts.latin covers Latin letters and digits; fonts.mono covers Latin letters and digits.
  - palette.source is brand or per-video-game (per-video-game names the game); retro may use a per-video game palette that
    falls back to the brand colours.
  - contrast: text, highlight and card colours against the plate reach typography.palette.min_contrast_ratio, or an outline
    colour reaches outline_min_contrast_ratio against both the text colour and the plate.
  - brand defaults: an retro kit (style_pack retro-8bit) uses the pixel pair, an Automatest kit the tech pair, unless the
    kit records an owner override in fonts.override_note.
Exit 0 pass, 1 FAIL, 2 bad input."""
import argparse, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "../../.."))
sys.path.insert(0, os.path.join(ROOT, "shared/scripts"))
import house_standards  # noqa: E402

AR_BASE = [0x0628, 0x0644, 0x0645, 0x0627, 0x064A]
AR_FORMS = [0xFE91, 0xFE92, 0xFE90, 0xFEDF, 0xFEE0, 0xFEE3, 0xFEE4]   # beh/lam/meem joined forms
LATIN = [0x41, 0x5A, 0x61, 0x7A, 0x30, 0x39]


def lum(hexs):
    h = hexs.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def rgb_from_hex(hexs):
    h = str(hexs).strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        raise ValueError(f"invalid hex colour: {hexs!r}")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _norm_hex(hexs):
    r, g, b = rgb_from_hex(hexs)
    return f"#{r:02X}{g:02X}{b:02X}"


def max_channel_dist(a, b):
    ra, rb = rgb_from_hex(a), rgb_from_hex(b)
    return max(abs(x - y) for x, y in zip(ra, rb))


def check_caption_border_collision(kit, tol=40):
    """Ensure caption border / line colour cannot match caption text or dimmed ink within color_tol (text_alignment.py)."""
    bad, notes = [], []
    colors = kit.get("colors") or {}
    pal = kit.get("palette") or {}
    # Caption borders live in `colors.line` / `colors.captionBorder` and govern `layout.ts` `captionTextColors(kit.colors)`.
    borders = {}
    for k in ("line", "captionBorder"):
        v = colors.get(k)
        if isinstance(v, str) and v.strip().startswith("#"):
            borders[f"colors.{k}"] = v.strip()
    inks = {}
    for k in ("text", "ink", "gold", "accent", "accentAlt", "dim"):
        v = colors.get(k)
        if isinstance(v, str) and v.strip().startswith("#"):
            inks[f"colors.{k}"] = v.strip()
    emph = colors.get("emphasis") or {}
    if isinstance(emph, dict):
        for ek, ev in emph.items():
            if isinstance(ev, str) and ev.strip().startswith("#"):
                inks[f"colors.emphasis.{ek}"] = ev.strip()
    if not borders or not inks:
        if isinstance(pal.get("border"), str) and pal["border"].strip().startswith("#"):
            borders["palette.border"] = pal["border"].strip()
            for pk in ("text", "highlight"):
                v = pal.get(pk)
                if isinstance(v, str) and v.strip().startswith("#"):
                    inks[f"palette.{pk}"] = v.strip()
        if not borders or not inks:
            return bad, notes

    # Include dimmed ink (0.62 over rgba(17,17,17)) matching layout.ts captionTextColors()
    all_inks = list(inks.items())
    for name, hx in list(inks.items()):
        try:
            r, g, b = rgb_from_hex(hx)
        except ValueError:
            continue
        dr, dg, db = (int(round(v * 0.62 + 17 * 0.38)) for v in (r, g, b))
        all_inks.append((f"{name}(dimmed)", f"#{dr:02X}{dg:02X}{db:02X}"))

    for bname, bhx in borders.items():
        try:
            bhx_norm = _norm_hex(bhx)
        except ValueError:
            continue
        for iname, ihx in all_inks:
            try:
                ihx_norm = _norm_hex(ihx)
                dist = max_channel_dist(bhx_norm, ihx_norm)
            except ValueError:
                continue
            if dist <= tol:
                bad.append(
                    f"caption_border_collision: caption border {bname} ({bhx_norm}) collides with {iname} ({ihx_norm}) "
                    f"within color_tol={tol} (max channel diff {dist} <= {tol}; breaks text_alignment/caption_contrast isolation)"
                )
    if borders and not bad:
        notes.append(f"caption border colour(s) {list(borders.values())} clear all caption ink colours by > {tol}")
    return bad, notes


def check_caption_plate_delta(kit, min_delta=None):
    """Ensure configured colors.captionPlateRgb clears colors.bg by >= 2 * face_keepout_diff_level (#27)."""
    bad, notes = [], []
    colors = kit.get("colors") or {}
    plate = colors.get("captionPlateRgb")
    bg = colors.get("bg")
    if not (isinstance(plate, (list, tuple)) and len(plate) == 3 and isinstance(bg, str) and bg.strip().startswith("#")):
        return bad, notes
    try:
        pr, pg, pb = (int(plate[0]), int(plate[1]), int(plate[2]))
        br, bg_g, bb = rgb_from_hex(bg)
    except (TypeError, ValueError):
        return bad, notes
    floor = int(min_delta) if min_delta is not None else 2 * int(house_standards.get("qa_thresholds.face_keepout_diff_level"))
    diff = max(abs(pr - br), abs(pg - bg_g), abs(pb - bb))
    if diff < floor:
        note_str = str(colors.get("_note") or "")
        if "PLACEHOLDER" in note_str.upper() and [pr, pg, pb] == [17, 17, 17]:
            notes.append(
                f"captionPlateRgb {[pr, pg, pb]} vs placeholder bg {bg} (max_channel_diff={diff} < {floor}; replace in production kit)"
            )
        else:
            bad.append(
                f"caption_plate_delta_too_low: colors.captionPlateRgb {[pr, pg, pb]} vs colors.bg {bg} has "
                f"max_channel_diff={diff} < {floor} (2 * qa_thresholds.face_keepout_diff_level)"
            )
    else:
        notes.append(f"colors.captionPlateRgb {[pr, pg, pb]} clears colors.bg {bg} (max_channel_diff={diff} >= {floor})")
    return bad, notes


def contrast(a, b):
    la, lb = lum(a), lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def font_info(path):
    from fontTools.ttLib import TTFont
    f = TTFont(path, fontNumber=0)
    cmap = set(f.getBestCmap().keys())
    feats = set()
    if "GSUB" in f:
        feats = {r.FeatureTag for r in f["GSUB"].table.FeatureList.FeatureRecord}
    names = {f["name"].getDebugName(i) for i in (1, 16)} - {None}
    return cmap, feats, names


def check(kit_path, root):
    T = house_standards.get("typography")
    bad, notes = [], []
    kit = json.load(open(kit_path, encoding="utf-8"))
    fonts = kit.get("fonts") or {}
    for key in ("arabic", "latin", "mono"):
        v = fonts.get(key)
        if not isinstance(v, str) or not v.strip() or v.startswith("<"):
            bad.append(f"fonts.{key} missing" + (" (Arabic is mandatory)" if key == "arabic" else ""))
    lic = {e.get("family"): e for e in fonts.get("licences") or [] if isinstance(e, dict)}
    fams = {k: fonts.get(k) for k in ("arabic", "latin", "mono", "latinDisplay") if isinstance(fonts.get(k), str) and not fonts.get(k, "<").startswith("<")}
    infos = {}
    for role, fam in fams.items():
        e = lic.get(fam)
        if not e:
            bad.append(f"{role} font '{fam}' has no fonts.licences entry (licence and source must be recorded)"); continue
        if e.get("licence") not in T["allowed_licences"]:
            bad.append(f"font '{fam}' licence {e.get('licence')!r} is not a free-commercial licence {T['allowed_licences']}")
        if not e.get("source"):
            bad.append(f"font '{fam}' has no source recorded")
        fp = os.path.join(root, e.get("file", ""))
        lp = os.path.join(root, e.get("licence_file", ""))
        if not e.get("file") or not os.path.isfile(fp):
            bad.append(f"font '{fam}' file missing: {e.get('file')} (run fetch_fonts.sh)"); continue
        if not e.get("licence_file") or not os.path.isfile(lp):
            bad.append(f"font '{fam}' licence text missing: {e.get('licence_file')}")
        elif e.get("licence") == "OFL-1.1" and "Open Font License" not in open(lp, encoding="utf-8", errors="replace").read():
            bad.append(f"font '{fam}' licence text {e.get('licence_file')} is not the SIL Open Font License")
        try:
            infos[role] = font_info(fp)
        except Exception as ex:  # noqa: BLE001
            bad.append(f"font '{fam}' unreadable: {ex}"); continue
        if fam not in infos[role][2]:
            bad.append(f"font file {e.get('file')} is not family '{fam}' ({sorted(infos[role][2])})")
    if "arabic" in infos:
        cmap, feats, _ = infos["arabic"]
        miss = [hex(c) for c in AR_BASE + AR_FORMS if c not in cmap]
        if miss or not {"init", "medi", "fina"} <= feats:
            bad.append(f"fonts.arabic '{fams['arabic']}' does not shape joined Arabic (missing glyphs {miss}, features {sorted({'init','medi','fina'} - feats)})")
    for role in ("latin", "mono"):
        if role in infos:
            miss = [hex(c) for c in LATIN if c not in infos[role][0]]
            if miss:
                bad.append(f"fonts.{role} '{fams[role]}' lacks Latin letters or digits {miss}")
    pal = kit.get("palette")
    if not isinstance(pal, dict):
        bad.append("palette missing (palette.source, text, highlight, card, plate)")
    else:
        src = pal.get("source")
        if src not in T["palette"]["sources"]:
            bad.append(f"palette.source {src!r} is not one of {T['palette']['sources']}")
        if src == "per-video-game" and (not pal.get("game") or str(pal.get("game")).startswith("<")):
            bad.append("palette.source per-video-game must name the featured game in palette.game")
        if src == "per-video-game" and pal.get("fallback") != "brand":
            bad.append("a per-video-game palette must declare fallback = brand")
        plate = pal.get("plate")
        P = T["palette"]
        for role in ("text", "highlight", "card"):
            c = pal.get(role)
            if not c or not plate:
                bad.append(f"palette.{role} or palette.plate missing"); continue
            cr = contrast(c, plate)
            if cr >= P["min_contrast_ratio"]:
                notes.append(f"palette.{role} {c} on {plate}: {cr:.2f}:1"); continue
            o = pal.get("outline")
            if o and contrast(o, c) >= P["outline_min_contrast_ratio"] and contrast(o, plate) >= P["outline_min_contrast_ratio"]:
                notes.append(f"palette.{role} {c} on {plate}: {cr:.2f}:1, outline {o} carries legibility"); continue
            bad.append(f"palette.{role} {c} on plate {plate}: contrast {cr:.2f}:1 < {P['min_contrast_ratio']} and no sufficient outline")
    pack = kit.get("style_pack")
    want = T["brands"].get(pack)
    if isinstance(want, dict) and not fonts.get("override_note"):
        for role in ("arabic", "latin", "mono"):
            if fonts.get(role) != want[role]:
                bad.append(f"style_pack {pack}: fonts.{role} is {fonts.get(role)!r}, brand default is {want[role]!r} (record fonts.override_note for an owner-approved change)")
    cb_bad, cb_notes = check_caption_border_collision(kit)
    bad.extend(cb_bad)
    notes.extend(cb_notes)
    cp_bad, cp_notes = check_caption_plate_delta(kit)
    bad.extend(cp_bad)
    notes.extend(cp_notes)
    return bad, notes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("kits", nargs="+"); ap.add_argument("--root", default=ROOT)
    a = ap.parse_args(argv)
    fail = 0
    for k in a.kits:
        try:
            bad, notes = check(k, a.root)
        except Exception as e:  # noqa: BLE001
            print(f"FAIL {k}: bad input {e}"); fail = 2; continue
        for n in notes:
            print(f"  {os.path.basename(k)}: {n}")
        for b in bad:
            msg = str(b).strip() or "unspecified typography check failure"
            print(f"FAIL {os.path.basename(k)}: {msg}")
        print(f"{os.path.basename(k)}: {'FAIL' if bad else 'PASS'}")
        fail = max(fail, 1 if bad else 0)
    return fail


if __name__ == "__main__":
    sys.exit(main())
