#!/usr/bin/env python3
"""check_ab_policy.py: enforce the A/B replacement rule against the merge-base (docs/setup/DEPENDENCY-POLICY.md).

Usage: python3 scripts/setup/check_ab_policy.py [--base REF] [--today YYYY-MM-DD]
  --base  git ref to compare with (default: env VP_AB_BASE, else merge-base of HEAD with origin/main, origin/master, origin/ChaosEngine/revamp-epic)
Exit 1 when a verified pin changed/was removed without a passing ab_record, when any record is malformed or failed,
or when any entry lacks its verification fields. Security exemptions pass with a warning. Read-only.
Use as a pre-push hook: scripts/setup/hooks/pre-push (see the policy doc)."""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _verify as V  # noqa: E402

SPEECH_MODEL_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:tts|asr|diariz\w*|whisper\w*|wav2vec2|chatterbox|ecapa|voxceleb|omnivoice\w*"
    r"|f5[-_ ]?tts|xtts|coqui|kokoro|piper|qwen3[-_ ]?tts|speechbrain|speaker[-_ ]?similarity"
    r"|silero[-_ ]?vad|vad|forced[-_ ]?alignment|ctc[-_ ]?alignment|voice[-_ ]?clone"
    r"|text[-_ ]to[-_ ]speech|voice)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_GPL_PROSE = r"(?<!lesser\s)(?<!lgpl[-\s])(?:gnu\s+)?(?:affero\s+)?general\s+public\s+licen[cs]e"
BLOCKED_SPEECH_COPYLEFT_STRICT_RE = re.compile(
    r"(?i)(?:(?<![A-Za-z])A?GPL(?:[-_ ]?[0-9.]+(?:-(?:only|or-later))?)?|" + _GPL_PROSE + r")"
)
BLOCKED_SPEECH_COPYLEFT_RE = re.compile(
    r"(?i)(?<!without\s)(?<!not\s)(?<!no\s)(?<!zero\s)"
    r"(?:(?<![A-Za-z])A?GPL(?:[-_ ]?[0-9.]+(?:-(?:only|or-later))?)?|" + _GPL_PROSE + r")"
)
_NC_BODY = (
    r"(?:cc[-_ ]?by(?:[-_ ]?[0-9.]+)?[-_ ]?nc(?:[-_ ]?(?:sa|nd))?(?:[-_ ]?[0-9.]+)*"
    r"|non[-_ ]?commercial|nc[-_ ]?only|research[-_ ]?only"
    r"|academic[-_ ]?(?:research[-_ ]?)?only|academic[-_ ]?dataset"
    r"|unverified-academic-dataset-taint|polyform[-_ ]?nc(?:[-_ ]?[0-9.]+)?)"
)
BLOCKED_SPEECH_NC_STRICT_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])" + _NC_BODY + r"(?![A-Za-z0-9])"
)
BLOCKED_SPEECH_NC_RE = re.compile(
    r"(?i)(?<!without\s)(?<!not\s)(?<!no\s)(?<!zero\s)"
    r"(?<![A-Za-z0-9])" + _NC_BODY + r"(?![A-Za-z0-9])"
)
PLACEHOLDER_RE = re.compile(
    r"^(?:pending|tbc|tbd|todo|unknown|unverified|none|n/a|na|-+|\?+|noassertion)(?=$|[\s:;,._/-])",
    re.IGNORECASE,
)


def is_speech_model_entry(file_rel, entry):
    """Return True for TTS, ASR, CTC alignment, or diarization/speaker entries in models.lock.json."""
    if not isinstance(entry, dict) or not str(file_rel or "").endswith("models.lock.json"):
        return False
    if entry.get("kind") in ("font", "system-font"):
        return False
    blob = " ".join([
        str(entry.get("id", "")),
        str(entry.get("repo", "")),
        str(entry.get("role", "")),
    ])
    return bool(SPEECH_MODEL_RE.search(blob))


def validate_speech_model_entry(key, entry):
    """Fail-closed licence and dataset-provenance gate for TTS/ASR/diarization lock entries (#193)."""
    bad = []
    wl = entry.get("weights_licence")
    dp = entry.get("dataset_provenance")
    if not isinstance(wl, str) or not wl.strip() or PLACEHOLDER_RE.match(wl.strip()):
        bad.append(f"{key}: missing or placeholder weights_licence for TTS/ASR/diarization entry")
    if not isinstance(dp, str) or not dp.strip() or PLACEHOLDER_RE.match(dp.strip()):
        bad.append(f"{key}: missing or placeholder dataset_provenance for TTS/ASR/diarization entry")
    for field in ("licence", "code_licence", "weights_licence", "dataset_provenance"):
        val = entry.get(field)
        if not isinstance(val, str) or not val.strip():
            continue
        copyleft_re = BLOCKED_SPEECH_COPYLEFT_RE if field == "dataset_provenance" else BLOCKED_SPEECH_COPYLEFT_STRICT_RE
        nc_re = BLOCKED_SPEECH_NC_RE if field == "dataset_provenance" else BLOCKED_SPEECH_NC_STRICT_RE
        cm = copyleft_re.search(val)
        if cm:
            bad.append(f"{key}: blocked copyleft licence {cm.group(0)!r} in {field}")
        nm = nc_re.search(val)
        if nm:
            bad.append(f"{key}: blocked non-commercial licence/provenance {nm.group(0)!r} in {field}")
    return bad


def check_speech_model_licences(entries):
    """Validate weights_licence and dataset_provenance across all TTS/ASR/diarization lock entries."""
    fails = []
    for key, rec in sorted(entries.items()):
        if is_speech_model_entry(rec.get("file"), rec.get("entry")):
            fails.extend(validate_speech_model_entry(key, rec["entry"]))
    return fails


def check_speech_lock_file(root):
    """Fail closed on speech lock rows even when verification is n/a and load_state skips them."""
    path = Path(root) / "docs" / "setup" / "models.lock.json"
    if not path.is_file():
        return []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"docs/setup/models.lock.json: invalid JSON ({exc})"]
    fails = []
    rows = doc.get("models", []) if isinstance(doc, dict) else []
    for entry in rows:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        if is_speech_model_entry("docs/setup/models.lock.json", entry):
            fails.extend(validate_speech_model_entry(f"docs/setup/models.lock.json::{entry['id']}", entry))
    return fails


def find_base(root=V.REPO):
    env = os.environ.get("VP_AB_BASE", "").strip()
    if env and set(env) != {"0"}:
        ok = subprocess.run(["git", "rev-parse", "--verify", "-q", env + "^{commit}"], cwd=root, capture_output=True, timeout=30)
        if ok.returncode == 0:
            return env
    for ref in ("origin/main", "origin/master", "origin/ChaosEngine/revamp-epic"):
        r = subprocess.run(["git", "merge-base", "HEAD", ref], cwd=root, capture_output=True, text=True, timeout=30)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return None


def run(base_ref, today=None, root=V.REPO, log=print):
    new, records, errs = V.load_state(V.Source(None, root))
    speech_fails = list(dict.fromkeys([*check_speech_model_licences(new), *check_speech_lock_file(root)]))
    fails = list(errs) + V.schema_problems(new, root) + speech_fails
    if base_ref is None:
        log("WARN no merge-base found: only the schema was checked (set VP_AB_BASE or fetch origin)")
        base = {}
    else:
        base, _, _ = V.load_state(V.Source(base_ref, root))
    f, w, n = V.evaluate(base, new, records, today)
    fails += f
    for x in n:
        log("NOTE " + x)
    for x in w:
        log("WARN " + x)
    for x in fails:
        log("FAIL " + x)
    un = V.unverified(new)
    log(f"ab-policy: {len(new)} entries, {len(un)} unverified, {len(fails)} FAIL, {len(w)} WARN (base {base_ref})")
    return 1 if fails else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base")
    ap.add_argument("--today")
    a = ap.parse_args(argv)
    return run(a.base or find_base(), V.parse_date(a.today) if a.today else None)


if __name__ == "__main__":
    sys.exit(main())
