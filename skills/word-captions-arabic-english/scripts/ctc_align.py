#!/usr/bin/env python3
"""ctc_align.py WAV WORDS.json OUT.json [--lang en|ar] [--device cuda|cpu]

CTC forced alignment of the SPOKEN words onto the audio (20 ms frames), so burned-in captions follow the real onsets.
WORDS.json is a list of {w, s?, e?} or canonical {"words": [{word, start?, end?, ...}]}; `w`/`word` is aligned, and
existing `s`/`e` (`start`/`end`) spans are used to anchor out-of-vocab code-switched Latin/numeric tokens under `--lang ar`
so they stay on their spoken window instead of smearing across silence pauses. Writes [{w, s, e, src: "ctc", ...}].
  en: torchaudio WAV2VEC2_ASR_BASE_960H (permissive licence)
  ar: jonatasgrosman/wav2vec2-large-xlsr-53-arabic (Apache-2.0; Arabic letters only: Latin/digit tokens get no CTC span
      and are anchored to their bounded Whisper span when available, else placed evenly between neighbours). NOT the torchaudio MMS_FA bundle (CC-BY-NC).
Pure helpers (`normalise_ar`, `normalise_en`, `fill_gaps`, `onset_drift`) are importable and unit-tested; torch is imported lazily.
Models are pinned: the locked local copies from skills/transcription/scripts/fetch_asr_models.py (ctc-ar, ctc-en) are verified (size every run, SHA256 on first
use) and required; --allow-unpinned is the trial escape (ar then still downloads the LOCKED revision, not the floating default).
Aligning text that differs from the audio is garbage-in: use verbatim ASR text, never the script (card `captions-ar-en`)."""
import argparse, json, math, os, re, sys, unicodedata
from pathlib import Path

AR_MODEL = "jonatasgrosman/wav2vec2-large-xlsr-53-arabic"
_ASR_SCRIPTS = Path(__file__).resolve().parents[2] / "transcription/scripts"   # fetch_asr_models.py: the lock reader and the checksum verifier
_AR_DIACRITICS = re.compile(r"[\u064B-\u0655\u0640]")
_AR_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"})


def resolve_model(lang, allow_unpinned=False, env=None, lock=None, root=None, verify=False):
    """Pinned model source for the CTC aligner (skills/transcription/models.lock.json entries ctc-ar / ctc-en).
    ar -> (path, {}) of the checksum-verified local copy ($VP_CTC_AR_MODEL_DIR or <models root>/wav2vec2-large-xlsr-53-arabic); size is checked every run,
          SHA256 on first use (cached .verified marker) or with verify=True. No local copy: refused unless allow_unpinned, then (AR_MODEL, {"revision": <locked commit>}),
          i.e. the hub download is still pinned to the locked revision, never the floating default branch.
    en -> (None, {}) after verifying the torchaudio checkpoint in the torch hub cache; a missing checkpoint is refused unless allow_unpinned
          (torchaudio then downloads it itself, unverified).
    A copy that fails verification is refused even with allow_unpinned. Raises SystemExit with the reason."""
    env = os.environ if env is None else env
    sys.path.insert(0, str(_ASR_SCRIPTS))
    import fetch_asr_models as fam
    lock = fam.load_lock() if lock is None else lock
    name = "ctc-ar" if lang == "ar" else "ctc-en"
    entry = lock[name]
    try:
        if lang == "ar":
            d = Path(env.get("VP_CTC_AR_MODEL_DIR") or fam.models_root(root) / entry["dest"])
            if (d / "pytorch_model.bin").is_file():
                fam.verify_locked(name, lock, root, verify, env, directory=d)
                return str(d), {}
            if allow_unpinned:
                return AR_MODEL, {"revision": entry["revision"]}
            raise SystemExit(f"ctc_align: no locked Arabic CTC model at {d}. Run: python3 skills/transcription/scripts/fetch_asr_models.py ctc-ar "
                             "(then export VP_CTC_AR_MODEL_DIR=<that folder> if it is not under the default models root), or pass --allow-unpinned for a trial.")
        ck = fam.torch_checkpoints(env) / Path(entry["dest"]).name
        if ck.is_file():
            fam.verify_locked(name, lock, root, verify, env)
            return None, {}
        if allow_unpinned:
            return None, {}
        raise SystemExit(f"ctc_align: no locked English CTC checkpoint at {ck}. Run: python3 skills/transcription/scripts/fetch_asr_models.py ctc-en, or pass --allow-unpinned for a trial.")
    except fam.VerifyError as e:
        raise SystemExit(f"ctc_align: locked {name} failed verification: {e}. Re-fetch it with fetch_asr_models.py")


def normalise_ar(word):
    w = unicodedata.normalize("NFKD", word)
    return _AR_DIACRITICS.sub("", w).translate(_AR_FOLD)


def normalise_en(word):
    return re.sub(r"[^A-Z']", "", word.upper())


def _valid_span(sp):
    if sp is None or len(sp) != 2:
        return False
    s, e = sp
    return (isinstance(s, (int, float)) and not isinstance(s, bool)
            and isinstance(e, (int, float)) and not isinstance(e, bool)
            and math.isfinite(s) and math.isfinite(e) and e > s >= 0.0)


def fill_gaps(spans, floor=0.04, fallback_spans=None):
    """spans: list of (s, e) or None per word (None = no CTC token, e.g. Latin/numeric code-switched tokens under --lang ar).
    When `fallback_spans` (from input Whisper timestamps) provides valid spans for a contiguous None run, anchor each token
    to its Whisper span clamped inside [lo, hi] so English/numeric words do not smear across surrounding silence pauses.
    Otherwise divide [lo, hi] evenly. Returns list of monotonic non-overlapping (s, e) tuples."""
    out = list(spans)
    n = len(out)
    i = 0
    while i < n:
        if out[i] is None:
            j = i
            while j < n and out[j] is None:
                j += 1
            count = j - i
            lo = out[i - 1][1] if i > 0 else 0.0
            has_right = j < n
            hi = out[j][0] if has_right else None
            use_fb = (fallback_spans is not None
                      and len(fallback_spans) == n
                      and all(_valid_span(fallback_spans[k]) for k in range(i, j)))
            if use_fb:
                anchored = []
                cur_lo = lo
                ok = True
                avail = (hi - lo) if has_right else None
                sub_floor = min(floor, avail / count) if (has_right and avail > 0) else floor
                sub_floor = max(sub_floor, 1e-4)
                for idx_in_run, k in enumerate(range(i, j)):
                    rem = count - idx_in_run - 1
                    fs, fe = float(fallback_spans[k][0]), float(fallback_spans[k][1])
                    s = max(cur_lo, fs)
                    e = max(s + sub_floor, fe)
                    if has_right:
                        max_e = hi - rem * sub_floor
                        if max_e < cur_lo + sub_floor - 1e-9:
                            ok = False
                            break
                        if e > max_e:
                            e = max_e
                        if s > e - sub_floor:
                            s = max(cur_lo, e - sub_floor)
                        if e <= s:
                            ok = False
                            break
                    anchored.append((s, e))
                    cur_lo = e
                if ok:
                    for k, sp in zip(range(i, j), anchored):
                        out[k] = sp
                    i = j
                    continue
            # Fallback: even interpolation between aligned neighbours, preserving [lo, hi] when tight.
            eff_lo = out[i - 1][1] if i > 0 else (out[j][0] if has_right else 0.0)
            eff_hi = out[j][0] if has_right else eff_lo + floor * count
            if eff_hi <= eff_lo:
                eff_hi = eff_lo + (1e-3 if has_right else floor) * count
            step = (eff_hi - eff_lo) / count
            for k in range(i, j):
                out[k] = (eff_lo + step * (k - i), eff_lo + step * (k - i + 1))
            i = j
        else:
            i += 1
    return out


def onset_drift(a, b):
    """a, b: equal-length lists of word start times (s). Returns dict of median/p90/max absolute and signed median (ms)."""
    import numpy as np
    d = np.array([y - x for x, y in zip(a, b)], dtype=float)
    ad = np.abs(d)
    return {"n": int(len(d)), "median_abs_ms": float(np.median(ad) * 1000), "p90_abs_ms": float(np.percentile(ad, 90) * 1000),
            "max_abs_ms": float(ad.max() * 1000), "median_signed_ms": float(np.median(d) * 1000)}


def _load(lang, device, allow_unpinned=False):
    import torch, torchaudio
    if lang == "ar":
        from transformers import Wav2Vec2ForCTC, Wav2Vec2Processor
        src, kw = resolve_model("ar", allow_unpinned)   # locked, checksum-verified local copy; never the floating hub default
        proc = Wav2Vec2Processor.from_pretrained(src, **kw)
        model = Wav2Vec2ForCTC.from_pretrained(src, **kw).to(device).eval()
        vocab = proc.tokenizer.get_vocab()
        blank, sep = proc.tokenizer.pad_token_id, vocab.get("|")
        tok = lambda w: [vocab[c] for c in normalise_ar(w) if c in vocab and c != "|"]

        def emit(y):
            x = torch.from_numpy((y - y.mean()) / (y.std() + 1e-7)).unsqueeze(0).to(device)
            return torch.log_softmax(model(x).logits.float(), -1)[0].cpu()
    else:
        resolve_model("en", allow_unpinned)
        bundle = torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H
        model = bundle.get_model().to(device).eval()
        vocab = {c: i for i, c in enumerate(bundle.get_labels())}
        blank, sep = 0, vocab["|"]
        tok = lambda w: [vocab[c] for c in normalise_en(w) if c in vocab]

        def emit(y):
            return torch.log_softmax(model(torch.from_numpy(y).unsqueeze(0).to(device))[0].float(), -1)[0].cpu()
    return emit, tok, blank, sep


def word_scores_from_merged(merged_spans, idx):
    """Mean CTC token probability per word from torchaudio merge_tokens spans; None for fallback-anchored words."""
    out = []
    for item in idx:
        if item is None:
            out.append(None)
            continue
        i0, i1 = item
        vals = []
        for k in range(i0, i1):
            sc = getattr(merged_spans[k], "score", None)
            if isinstance(sc, (int, float)) and not isinstance(sc, bool) and math.isfinite(sc):
                vals.append(float(sc))
        out.append(round(sum(vals) / len(vals), 4) if vals else None)
    return out


def align(y, words, lang="en", device="cuda", sr=16000, allow_unpinned=False, fallback_spans=None, return_scores=False):
    if not words:
        return ([], []) if return_scores else []
    import torch, torchaudio
    emit, tok, blank, sep = _load(lang, device, allow_unpinned)
    with torch.inference_mode():
        lp = emit(y)
    fd = (len(y) / sr) / lp.shape[0]
    tg, idx = [], []
    for w in words:
        t = tok(w)
        if not t:
            idx.append(None); continue
        if tg and sep is not None:
            tg.append(sep)
        idx.append((len(tg), len(tg) + len(t))); tg.extend(t)
    if not tg:
        filled = fill_gaps([None] * len(words), fallback_spans=fallback_spans)
        return (filled, [None] * len(words)) if return_scores else filled
    ali, sc = torchaudio.functional.forced_align(lp.unsqueeze(0), torch.tensor([tg], dtype=torch.int32), blank=blank)
    ms = torchaudio.functional.merge_tokens(ali[0], sc[0].exp())
    if len(ms) != len(tg):
        raise RuntimeError(f"alignment collapsed ({len(ms)} spans for {len(tg)} tokens): text does not match the audio")
    spans = [None if i is None else (ms[i[0]].start * fd, ms[i[1] - 1].end * fd) for i in idx]
    filled = fill_gaps(spans, fallback_spans=fallback_spans)
    if return_scores:
        return filled, word_scores_from_merged(ms, idx)
    return filled


def _extract_fallback_spans(words):
    out = []
    for x in words:
        s = x.get("s", x.get("start"))
        e = x.get("e", x.get("end"))
        out.append((s, e) if _valid_span((s, e)) else None)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("wav"); ap.add_argument("words"); ap.add_argument("out")
    ap.add_argument("--lang", default="en", choices=("en", "ar")); ap.add_argument("--device", default="cuda")
    ap.add_argument("--allow-unpinned", action="store_true", help="trial only: allow a model that is not the checksum-locked local copy")
    a = ap.parse_args(argv)
    import soundfile as sf, torch, torchaudio
    y, sr = sf.read(a.wav, dtype="float32")
    y = y if y.ndim == 1 else y.mean(1)
    if sr != 16000:
        y = torchaudio.functional.resample(torch.from_numpy(y), sr, 16000).numpy()
    with open(a.words, encoding="utf-8") as fh:
        words = json.load(fh)
    words = words["words"] if isinstance(words, dict) else words   # canonical envelope or legacy list
    words = [{**x, "w": x.get("w", x.get("word"))} for x in words]
    fb = _extract_fallback_spans(words)
    spans, scores = align(
        y, [w["w"] for w in words], a.lang, a.device,
        allow_unpinned=a.allow_unpinned, fallback_spans=fb, return_scores=True,
    )
    payload = []
    for w, (s, e), ctc_sc in zip(words, spans, scores):
        row = {"w": w["w"], "s": round(s, 3), "e": round(e, 3), "src": "ctc"}
        if ctc_sc is not None:
            row["ctc_score"] = ctc_sc
        payload.append(row)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
