# SPDX-License-Identifier: Apache-2.0
"""HTTP-Range studio audio stream ingest, 3-tier acoustic classifier, and multi-arch bilingual LoRA gate.

Implements Wave VSR-AZ Phase-2 decisions for `AutomatestHQ/chaos-cut` (ADR-VSR-AZ-001..004):
1. Builds read-only loopback HTTP-Range `ffmpeg -vn` PCM extraction commands at the house
   audio sample rate (`qa_thresholds.audio_sample_rate_hz`), preferring lightweight
   audio-identical `.mkv` companions over multi-GB `.mp4` containers.
2. Classifies shoots into Tier-1A (dead-dry boom mic), Tier-1B (close studio mic + DFN3/dereverb),
   Tier-2 (OBS-gated roomier reserve), and Excluded (post-edited BGM mixes, clipped peaks,
   or high-slapback untreated rooms).
3. Enforces [4.0 s, 11.5 s] bilingual clause hygiene (0 MSA tanween, native Latin technical nouns,
   single-pass longest-first word-bounded acronym spacing).
4. Enforces causal-shifted Chatterbox T3 cross-entropy alignment (`logits[:, :-1]` vs `labels[:, 1:]`,
   vocab 2,352, Gate-0 loss < ln(vocab)), selective `speaker_encoder.*` grafting for
   `Egy_Arabic_Qwen3-TTS-12Hz-1.7B-Base` (`tts_model_type="base"`), unscripted T3 word-insertion
   penalties, and SPDX commercial-safe firewall checks before sealed blind evaluation at the house
   integrated loudness target.
"""

from __future__ import annotations

from dataclasses import dataclass
import errno
import fcntl
import ipaddress
import math
import os
from pathlib import Path
import re
import stat
import sys
from typing import Mapping, Sequence
import urllib.parse

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import _cut3_hardening  # noqa: E402
import house_standards  # noqa: E402
import voice_weights_firewall  # noqa: E402

TANWEEN_RE = re.compile(r"[\u064b\u064c\u064d]")
EXPORT_MARKER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|[/_ -])final(?:[/_ .-]|$)", re.IGNORECASE),
    re.compile(r"_part[0-9]+", re.IGNORECASE),
)
EXPORT_FILENAME_PATTERN = re.compile(r"^[A-Za-z].*_[0-9]+\.(?:mp4|mov|mkv)$", re.IGNORECASE)
RAW_CAMERA_TIMESTAMP_RE = re.compile(r"^202[0-9]{5}_[0-9]{6}_[0-9]+\.")
CLAUSE_MIN_S = 4.0
CLAUSE_MAX_S = 11.5
ARCH1_MTL_VOCAB_SIZE = 2352
ARCH1_AR_LANG_TOKEN_ID = 721
PHASE2_HARD_BLOCKED_MODELS: frozenset[str] = frozenset(
    {
        "debpalash/voicestudio",
        "k2-fsa/omnivoice",
        "bosonai/higgs-audio-v2-tokenizer",
    }
)


@dataclass(frozen=True)
class RawStudioShootMeta:
    folder: str
    filename: str
    drive_id: str
    owner_email: str
    duration_s: float
    size_gb: float
    peak_dbfs: float
    raw_snr_p90_p10_db: float
    p10_noise_floor_dbfs: float
    pause_tail_40_120ms_db: float
    untreated_room_echo_flagged: bool = False


@dataclass(frozen=True)
class ShootTierVerdict:
    tier: str
    include_in_tier1_gold: bool
    requires_dfn3_and_studio_dereverb: bool
    reason: str


def _is_finite_number(value: object) -> bool:
    try:
        _cut3_hardening.require_finite_number(value, "metric")
        return True
    except ValueError:
        return False


def _validate_loopback_host(host: str) -> str:
    if not isinstance(host, str) or not host or host != host.strip() or "%" in host:
        raise ValueError(f"Invalid loopback_host: {host!r}")
    if any(ch.isspace() for ch in host) or _cut3_hardening.has_cf_or_ctrl_chars(host):
        raise ValueError(f"Invalid loopback_host: {host!r}")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError as exc:
        raise ValueError(f"loopback_host must be a literal loopback IP address: {host!r}") from exc
    if not addr.is_loopback or getattr(addr, "ipv4_mapped", None) is not None:
        raise ValueError(f"Non-loopback host rejected (SSRF guard): {host!r}")
    return f"[{addr}]" if isinstance(addr, ipaddress.IPv6Address) else str(addr)


def _encode_rel_folder(folder: str) -> str:
    if not isinstance(folder, str) or not folder or _cut3_hardening.has_cf_or_ctrl_chars(folder):
        raise ValueError(f"Invalid folder: {folder!r}")
    if "\\" in folder or "?" in folder or "#" in folder:
        raise ValueError(f"Forbidden URL character in folder: {folder!r}")
    if folder.startswith("/") or folder.endswith("/"):
        raise ValueError(f"Folder must be relative without leading/trailing slash: {folder!r}")
    segments = folder.split("/")
    encoded: list[str] = []
    for seg in segments:
        if not seg or seg in (".", ".."):
            raise ValueError(f"Path traversal or empty segment in folder: {folder!r}")
        encoded.append(urllib.parse.quote(seg, safe=""))
    return "/".join(encoded)


def _encode_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename or _cut3_hardening.has_cf_or_ctrl_chars(filename):
        raise ValueError(f"Invalid filename: {filename!r}")
    if "/" in filename or "\\" in filename or "?" in filename or "#" in filename:
        raise ValueError(f"Forbidden path/URL character in filename: {filename!r}")
    if filename in (".", ".."):
        raise ValueError(f"Path traversal filename rejected: {filename!r}")
    return urllib.parse.quote(filename, safe="")


def _split_confined_rel_parts(
    output_wav_path: str,
    *,
    allowed_root: str | Path | None = None,
) -> tuple[Path | None, Path, tuple[str, ...]]:
    clean = _cut3_hardening.guard_ffmpeg_operand(output_wav_path, "output_wav_path")
    if clean.endswith(("/", "/.")) or clean == ".":
        raise ValueError(f"Directory output_wav_path rejected: {output_wav_path!r}")
    candidate = Path(clean)
    if ".." in candidate.parts:
        raise ValueError(f"Path traversal rejected in output_wav_path: {output_wav_path!r}")
    if allowed_root is None:
        return None, candidate, ()
    root_raw = Path(allowed_root)
    if not root_raw.exists() or not root_raw.is_dir():
        raise ValueError(f"allowed_root must be an existing directory: {allowed_root!r}")
    root_real = root_raw.resolve(strict=True)
    if candidate.is_absolute():
        rel: Path | None = None
        for base in (root_real, root_raw):
            try:
                rel = candidate.relative_to(base)
                break
            except ValueError:
                continue
        if rel is None:
            raise ValueError(f"output_wav_path escapes allowed_root: {output_wav_path!r}")
    else:
        rel = candidate
    parts = tuple(p for p in rel.parts if p != ".")
    if not parts or any(p in ("", "..") for p in parts):
        raise ValueError(f"Invalid confined output path: {output_wav_path!r}")
    return root_real, candidate, parts


def _walk_check_components(base: Path, parts: tuple[str, ...]) -> Path:
    cur = base
    for idx, part in enumerate(parts):
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            continue
        except OSError as exc:
            if exc.errno == errno.ENOTDIR:
                raise ValueError(f"Non-directory parent in output_wav_path: {cur}") from exc
            raise
        if stat.S_ISLNK(st.st_mode):
            raise ValueError(f"Symlink component rejected in output_wav_path: {cur}")
        is_leaf = idx == len(parts) - 1
        if is_leaf and not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular output_wav_path rejected: {cur}")
        if not is_leaf and not stat.S_ISDIR(st.st_mode):
            raise ValueError(f"Non-directory parent in output_wav_path: {cur}")
    return cur


def verify_confined_output_path(
    output_wav_path: str,
    *,
    allowed_root: str | Path | None = None,
) -> Path:
    """Validate output path syntax, reject traversal/options/URI schemes, and block symlinks."""
    root_real, candidate, parts = _split_confined_rel_parts(output_wav_path, allowed_root=allowed_root)
    if root_real is None:
        anchor = Path(candidate.anchor) if candidate.is_absolute() else Path(".")
        rel_parts = tuple(p for p in candidate.parts if p not in (candidate.anchor, "."))
        if not rel_parts:
            raise ValueError(f"Directory output_wav_path rejected: {output_wav_path!r}")
        checked = _walk_check_components(anchor, rel_parts)
        out = checked if candidate.is_absolute() else Path(*rel_parts)
    else:
        out = _walk_check_components(root_real, parts)
    _cut3_hardening.guard_ffmpeg_operand(str(out), "output_wav_path")
    return out


def open_output_wav_nofollow(
    output_wav_path: str,
    *,
    allowed_root: str | Path,
) -> int:
    """Open an output WAV file descriptor confined under allowed_root with O_NOFOLLOW at every hop."""
    root_real, _candidate, parts = _split_confined_rel_parts(output_wav_path, allowed_root=allowed_root)
    assert root_real is not None
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    cur_fd = os.open(root_real, dir_flags)
    try:
        for part in parts[:-1]:
            try:
                next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise ValueError(f"Symlink parent directory rejected: {part!r}") from exc
                if exc.errno == errno.ENOTDIR:
                    try:
                        if stat.S_ISLNK(os.lstat(part, dir_fd=cur_fd).st_mode):
                            raise ValueError(f"Symlink parent directory rejected: {part!r}") from exc
                    except OSError:
                        pass
                    raise ValueError(f"Non-directory parent rejected: {part!r}") from exc
                raise
            os.close(cur_fd)
            cur_fd = next_fd
        try:
            leaf_fd = os.open(
                parts[-1],
                os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
                dir_fd=cur_fd,
            )
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise ValueError(f"Symlink output target rejected: {parts[-1]!r}") from exc
            if exc.errno == errno.ENXIO:
                raise ValueError(f"Non-regular output target rejected (FIFO/device): {parts[-1]!r}") from exc
            if exc.errno == errno.EISDIR:
                raise ValueError(f"Directory output target rejected: {parts[-1]!r}") from exc
            raise
        try:
            if not stat.S_ISREG(os.fstat(leaf_fd).st_mode):
                raise ValueError(f"Non-regular output target rejected: {parts[-1]!r}")
            flags = fcntl.fcntl(leaf_fd, fcntl.F_GETFL)
            fcntl.fcntl(leaf_fd, fcntl.F_SETFL, flags & ~os.O_NONBLOCK)
        except BaseException:
            os.close(leaf_fd)
            raise
        return leaf_fd
    finally:
        os.close(cur_fd)


def classify_studio_shoot_tier(
    shoot: RawStudioShootMeta,
    *,
    expected_owner_email: str,
) -> ShootTierVerdict:
    """Stratify raw studio shoots into Tier-1A, Tier-1B, Tier-2 Reserve, or Excluded."""
    expected_owner = expected_owner_email.strip().lower() if isinstance(expected_owner_email, str) else ""
    shoot_owner = shoot.owner_email.strip().lower() if isinstance(shoot.owner_email, str) else ""
    if not expected_owner or not shoot_owner:
        return ShootTierVerdict("EXCLUDED", False, False, "Missing owner identity.")
    if shoot_owner != expected_owner:
        return ShootTierVerdict("EXCLUDED", False, False, "Non-owner post-edited export (potential BGM/cuts).")
    if (
        not isinstance(shoot.folder, str)
        or not isinstance(shoot.filename, str)
        or _cut3_hardening.has_cf_or_ctrl_chars(shoot.folder)
        or _cut3_hardening.has_cf_or_ctrl_chars(shoot.filename)
    ):
        return ShootTierVerdict("EXCLUDED", False, False, "Invalid control character in shoot path metadata.")
    if not all(
        _is_finite_number(val)
        for val in (
            shoot.duration_s,
            shoot.size_gb,
            shoot.peak_dbfs,
            shoot.raw_snr_p90_p10_db,
            shoot.p10_noise_floor_dbfs,
            shoot.pause_tail_40_120ms_db,
        )
    ):
        return ShootTierVerdict("EXCLUDED", False, False, "Invalid non-finite acoustic or container metric.")
    if float(shoot.duration_s) <= 0.0 or float(shoot.size_gb) < 0.0:
        return ShootTierVerdict("EXCLUDED", False, False, "Invalid non-positive duration or negative file size.")

    joined = f"{shoot.folder}/{shoot.filename}"
    if any(p.search(joined) for p in EXPORT_MARKER_PATTERNS):
        return ShootTierVerdict("EXCLUDED", False, False, "Filename or folder matches post-production export pattern.")
    if EXPORT_FILENAME_PATTERN.search(shoot.filename) and not RAW_CAMERA_TIMESTAMP_RE.match(shoot.filename):
        return ShootTierVerdict("EXCLUDED", False, False, "Filename matches post-production export pattern.")
    if shoot.peak_dbfs >= -0.3:
        return ShootTierVerdict("EXCLUDED", False, False, f"Clipped sample peak ({shoot.peak_dbfs:.2f} dBFS >= -0.30 dBFS).")
    if shoot.untreated_room_echo_flagged:
        return ShootTierVerdict("EXCLUDED", False, False, "Untreated room slapback flagged during ear-check.")

    # Tier-1A: Dead-dry broadcast boom mic (e.g. -7.06 dBFS peak, 75.7 dB SNR, -60.1 dB tail)
    if (
        shoot.raw_snr_p90_p10_db >= 55.0
        and shoot.pause_tail_40_120ms_db <= -45.0
        and shoot.p10_noise_floor_dbfs <= -95.0
        and shoot.peak_dbfs <= -6.5
    ):
        return ShootTierVerdict("TIER_1A_BOOM_DRY", True, False, "Dead-dry close broadcast boom mic; zero dereverb needed.")

    # Tier-1B: Natural un-gated close studio mic with steady AC floor (-45..-60 dBFS) cleaned by DFN3
    if (
        25.0 <= shoot.raw_snr_p90_p10_db <= 50.0
        and -60.0 <= shoot.p10_noise_floor_dbfs <= -45.0
        and shoot.pause_tail_40_120ms_db <= -19.5
    ):
        return ShootTierVerdict(
            "TIER_1B_STUDIO_CLOSE",
            True,
            True,
            "Close studio mic with steady room floor; clean via DeepFilterNet3 + --studio-dereverb (-16 LUFS stem).",
        )

    # Tier-2 Reserve: OBS hardware silence-gated or slightly roomier 4K/2.5K wall shoots
    if shoot.raw_snr_p90_p10_db >= 40.0 and shoot.pause_tail_40_120ms_db <= -40.0:
        return ShootTierVerdict(
            "TIER_2_RESERVE",
            False,
            True,
            "Clean speech with OBS silence gating or mild wall reflection; held in Tier-2 reserve.",
        )

    return ShootTierVerdict("EXCLUDED", False, False, "Below studio SNR or post-word decay floor.")


def select_lightweight_audio_twin_containers(
    shoots: Sequence[RawStudioShootMeta],
) -> list[RawStudioShootMeta]:
    """Deduplicate identical multi-container captures (e.g. 0.19 GB .mkv vs 11.9 GB .mp4 of same take)."""
    by_stem: dict[tuple[str, str, int], list[RawStudioShootMeta]] = {}
    for s in shoots:
        dur = _cut3_hardening.require_finite_number(s.duration_s, "duration_s", strict_gt=0.0)
        _cut3_hardening.require_finite_number(s.size_gb, "size_gb", min_value=0.0)
        stem = s.filename.rsplit(".", 1)[0].lower()
        key = (s.folder, stem, int(round(dur)))
        by_stem.setdefault(key, []).append(s)
    chosen: list[RawStudioShootMeta] = []
    for group in by_stem.values():
        chosen.append(
            sorted(
                group,
                key=lambda x: (float(x.size_gb), 0 if x.filename.lower().endswith(".mkv") else 1, x.filename, x.drive_id),
            )[0]
        )
    return chosen


def build_http_range_audio_extract_command(
    *,
    loopback_port: int,
    folder: str,
    filename: str,
    output_wav_path: str,
    loopback_host: str = "127.0.0.1",
    allowed_output_root: str | Path | None = None,
) -> list[str]:
    """Construct read-only loopback HTTP-Range `ffmpeg -vn` 24-bit PCM stream extraction argv."""
    port = _cut3_hardening.require_strict_int(loopback_port, "loopback_port", min_value=1024, max_value=65535)
    host_lit = _validate_loopback_host(loopback_host)
    enc_folder = _encode_rel_folder(folder)
    enc_file = _encode_filename(filename)
    resolved_out = verify_confined_output_path(output_wav_path, allowed_root=allowed_output_root)

    url = f"http://{host_lit}:{port}/{enc_folder}/{enc_file}"
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "http"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query != ""
        or parsed.fragment != ""
        or parsed.port != port
        or parsed.hostname is None
    ):
        raise ValueError(f"Constructed HTTP-Range URL failed invariant check: {url!r}")
    _validate_loopback_host(parsed.hostname)

    sample_rate_hz = _cut3_hardening.require_strict_int(
        house_standards.get("qa_thresholds.audio_sample_rate_hz"),
        "audio_sample_rate_hz",
        min_value=1,
    )

    return [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-protocol_whitelist", "http,tcp",
        "-i", url,
        "-vn", "-ac", "2", "-ar", str(sample_rate_hz), "-c:a", "pcm_s24le",
        str(resolved_out),
    ]


def apply_longest_first_bilingual_lexicon(
    text: str,
    lexicon: Mapping[str, str],
) -> str:
    """Apply single-pass word-bounded longest-first TTS respellings without cascading or backreference injection."""
    if not isinstance(text, str):
        raise ValueError("text must be a str")
    if not lexicon:
        return text
    for term, spoken in lexicon.items():
        if not isinstance(term, str) or not term.strip():
            raise ValueError(f"Lexicon term must be a non-empty string (got {term!r})")
        if not isinstance(spoken, str):
            raise ValueError(f"Lexicon replacement for {term!r} must be a string")
    ordered = sorted(lexicon.keys(), key=lambda k: (-len(k), k))
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(k) for k in ordered) + r")(?!\w)")
    return pattern.sub(lambda m: lexicon[m.group(0)], text)


def validate_bilingual_clause_hygiene(
    *,
    duration_s: float,
    transcript: str,
    required_latin_terms: Sequence[str] = (),
) -> tuple[bool, str]:
    """Validate [4.0 s, 11.5 s] duration window, zero MSA tanween, and native Latin technical orthography."""
    if not _is_finite_number(duration_s):
        return False, "duration_non_finite"
    dur = float(duration_s)
    if not (CLAUSE_MIN_S <= dur <= CLAUSE_MAX_S):
        return False, f"duration_out_of_window:{dur:.2f}s"
    if not isinstance(transcript, str) or not transcript.strip():
        return False, "empty_transcript"
    if TANWEEN_RE.search(transcript):
        return False, "msa_tanween_detected"
    for term in required_latin_terms:
        if not isinstance(term, str) or not term.strip():
            return False, "invalid_required_latin_term"
        if not re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", transcript, re.IGNORECASE):
            return False, f"missing_native_latin_term:{term}"
    return True, "ok"


def verify_causal_shifted_t3_gate0(
    *,
    logits_seq_len: int,
    labels_seq_len: int,
    max_token_id: int,
    initial_val_loss: float,
    vocab_size: int = ARCH1_MTL_VOCAB_SIZE,
) -> tuple[int, float]:
    """Verify causal 1-token shift (`logits[:, :-1]` vs `labels[:, 1:]`), vocab bound, and 0 <= loss < ln(vocab)."""
    logits_len = _cut3_hardening.require_strict_int(logits_seq_len, "logits_seq_len", min_value=2)
    labels_len = _cut3_hardening.require_strict_int(labels_seq_len, "labels_seq_len", min_value=2)
    vocab = _cut3_hardening.require_strict_int(vocab_size, "vocab_size", min_value=2)
    max_tok = _cut3_hardening.require_strict_int(max_token_id, "max_token_id", min_value=0)
    loss = _cut3_hardening.require_finite_number(initial_val_loss, "initial_val_loss", min_value=0.0)

    if logits_len != labels_len:
        raise ValueError(f"Mismatched or degenerate T3 sequence lengths: {logits_len} vs {labels_len}")
    if max_tok >= vocab:
        raise ValueError(f"Token ID {max_tok} out of mtl_tokenizer.json bounds [0, {vocab - 1}]")
    ceiling = math.log(float(vocab))
    if loss >= ceiling:
        raise ValueError(
            f"Initial validation loss {loss:.4f} >= ln({vocab})={ceiling:.4f}; label-shift bug detected!"
        )
    return logits_len - 1, ceiling


def filter_qwen3_speaker_encoder_graft_keys(
    upstream_base_tensor_keys: Sequence[str],
    egy_checkpoint_tts_model_type: str,
) -> tuple[list[str], str]:
    """Select strictly `speaker_encoder.*` weights from Qwen3-TTS-12Hz-1.7B-Base and promote model type to 'base'."""
    prefix = "speaker_encoder."
    seen: set[str] = set()
    grafted: list[str] = []
    for key in upstream_base_tensor_keys:
        if not isinstance(key, str) or not key or _cut3_hardening.has_cf_or_ctrl_chars(key) or any(ch.isspace() for ch in key):
            raise ValueError(f"Invalid tensor key in safetensors header: {key!r}")
        if key in seen:
            raise ValueError(f"Duplicate tensor key in safetensors header: {key!r}")
        seen.add(key)
        if key.startswith(prefix):
            if len(key) <= len(prefix):
                raise ValueError(f"Empty suffix on speaker_encoder tensor key: {key!r}")
            grafted.append(key)
    grafted.sort()
    if not grafted:
        raise ValueError("No speaker_encoder.* tensors found in upstream Qwen3-TTS-12Hz-1.7B-Base safetensors.")
    target_type = "base" if egy_checkpoint_tts_model_type in ("custom_voice", "base") else egy_checkpoint_tts_model_type
    if target_type != "base":
        raise ValueError(f"Unsupported Qwen3 TTS model_type for ICL/LoRA voice cloning: {egy_checkpoint_tts_model_type!r}")
    return grafted, target_type


def has_unscripted_word_insertion(
    *,
    asr_transcript: str,
    script_text: str,
    duration_s: float,
    max_expected_duration_s: float = 25.0,
    banned_hallucinations: Sequence[str] = ("وكمان", "الأسم", "الاسم"),
) -> bool:
    """Detect autoregressive T3 tail word insertions (such as VSR-v10 seed=1234 'وكمان الاسم') before blind pairing."""
    dur = _cut3_hardening.require_finite_number(duration_s, "duration_s", min_value=0.0)
    max_dur = _cut3_hardening.require_finite_number(max_expected_duration_s, "max_expected_duration_s", strict_gt=0.0)
    if not isinstance(asr_transcript, str) or not isinstance(script_text, str):
        raise ValueError("asr_transcript and script_text must be strings")
    for tok in banned_hallucinations:
        if tok and asr_transcript.count(tok) > script_text.count(tok):
            return True
    return dur > max_dur


def validate_az_lora_model_spdx(
    model_id: str,
    *,
    code_spdx: str | None = None,
    weights_spdx: str | None = None,
    tokenizer_spdx: str | None = None,
    commercial_outputs_ok: bool | None = None,
    pinned_revision: str | None = None,
    allowlist_path: Path = voice_weights_firewall.ALLOWLIST_PATH,
) -> dict[str, object]:
    """Enforce Phase-2 hard-firewalled exclusions and delegate SPDX validation to voice_weights_firewall."""
    if not isinstance(model_id, str) or not model_id.strip():
        raise voice_weights_firewall.WeightsFirewallError("Model id must be a non-empty string")
    if _cut3_hardening.has_cf_or_ctrl_chars(model_id):
        raise voice_weights_firewall.WeightsFirewallError(
            f"Model id contains forbidden control or Cf character: {model_id!r}"
        )
    stripped = model_id.strip()
    if stripped.endswith("/"):
        raise voice_weights_firewall.WeightsFirewallError(
            f"Model id must not have trailing slash: {model_id!r}"
        )
    if stripped.lower() in PHASE2_HARD_BLOCKED_MODELS:
        raise voice_weights_firewall.WeightsFirewallError(
            f"Model {stripped!r} is hard-firewalled by Wave VSR-AZ Phase-2 SPDX policy"
        )
    return voice_weights_firewall.validate_model_weights(
        stripped,
        code_spdx=code_spdx,
        weights_spdx=weights_spdx,
        tokenizer_spdx=tokenizer_spdx,
        commercial_outputs_ok=commercial_outputs_ok,
        pinned_revision=pinned_revision,
        allowlist_path=allowlist_path,
    )
