# Review request: skills/transcription (branch ChaosEngine/transcription)

Base: `origin/ChaosEngine/revamp-epic` 44e9500. Author: Shorts Director. Owner request (the owner, pt83u): every transcription skill we need and use is encoded in this repo so any agent on any device can reproduce our transcription, after sign-off by the team. **Nothing here is merged or published; merge into revamp-epic needs the owner's yes.**

Round 1 was 82c3a09 (Course Producer: NOT OK to merge; Orchestrator: MERGE AFTER; my "245 OK" claim was wrong, one test failed). Round 2 is the fix commit below and answers both reviews (REVIEW_RESPONSE sections). The watcher, setup and skill-tree branches are not merged; their contracts are met without them.

## REVIEW_RESPONSE: the course producer's findings
| # | Finding | Fix | Test (tests/test_transcription.py) | Commit |
| --- | --- | --- | --- | --- |
| P1.1 | Box path in REVIEW_REQUEST.md and the audit page: `test_no_box_paths_in_tracked_docs` red | paths removed from both files; a skill-local test repeats the check | `Verification.test_no_box_paths_in_the_skill_docs`; full suite re-run | c261f29 |
| P1.2 | Bare `large-v3` passed to the hub, no runtime hash check, engine 4.8.4 vs pin 4.9.2 accepted | `model_location` refuses unless `local-locked`; sizes every run, SHA256 on first use or `--verify` (`<file>.verified` marker); `--allow-unpinned` is a recorded trial override (`run.allow_unpinned`, `run.unpinned`, `run.model_source`) and `asr_qa.py` fails such a file (`provenance`); engine versions must equal `asr.pins`; a wrong hash is refused even with the flag | `RunAsr.*` (refusal, override recorded, size, marker, deep check, same-size corruption, wrong hash, engine pin, CLI refuses before the gate) | c261f29 |
| P1.2b | `ctc_align.py` floating default for the Arabic CTC model | locked verified local copy (`VP_CTC_AR_MODEL_DIR` or the models root), else refused; `--allow-unpinned` still uses the locked revision; English checkpoint verified from the torch cache | `CtcPinned.*` | c261f29 |
| P2.1 | `nvidia-smi` present but failing or timing out answered `no_gpu` | now `hold` (75, `--wait` retries); `no_gpu` only when the binary is missing | `GpuGate.test_nvidia_smi_present_but_query_failing_is_hold_so_wait_retries`, `test_missing_nvidia_smi_is_no_gpu_never_cpu` | c261f29 |
| P2.2 | Unknown temperature ran | GPU temp unreadable: `hold`; CPU temp unreadable: `hold` while `asr.gate.cpu_temp_required` (default true) | `GpuGate.test_unknown_temperature_holds_instead_of_running_blind` | c261f29 |
| P2.3 | `--dry-run` always exit 0 | returns the gate's code (0, 75, 3) | `RunAsr.test_dry_run_exits_with_the_gates_code_and_loads_nothing` | c261f29 |
| P2.4 | Arabic-Indic digits | folded to ASCII, tagged `num` before the Arabic check | `OmarP2.test_arabic_indic_digits_fold_to_ascii_and_are_tagged_num` | c261f29 |
| P2.5 | Glossary: single token, Latin only | multi-token keys and Arabic-script aliases, both glossary forms, longest first | `OmarP2.test_glossary_multi_token_and_arabic_aliases` | c261f29 |
| P2.6 | Unknown decision id silently ignored; ids depended on earlier decisions | unknown id, bad value, or decision without a script raises (CLI exit 2); ids are built from raw ASR and script only | `OmarP2.test_deviation_ids_do_not_depend_on_earlier_decisions`, `test_unknown_decision_id_and_bad_values_are_errors` | c261f29 |
| P2.7 | No WER/CER or deviation-rate gate | `asr_qa.py --script` (WER, CER), `--deviations` (rate), `--require-decisions`; warn and fail limits are `asr.qa.*` house keys | `OmarP2.test_wer_cer_gate_*`, `test_deviation_rate_gate_and_require_decisions`, `test_require_decisions_end_to_end_*` | c261f29 |
| P2.8 | Loop check compared raw strings, no phrase check | folded forms plus n-gram repeats; thresholds listed in `asr.qa.unmeasured` | `OmarP2.test_loop_detection_*`, `test_thresholds_are_house_keys_and_marked_unmeasured` | c261f29 |
| P2.9 | `asr.gpu.free_vram_mib_min` 3300 vs the 4147 the formula gives | set to 4147 (floor, equal to the formula on the 6144 MiB reference card) | `OmarP2.test_free_vram_floor_equals_the_formula_*` | c261f29 |
| D3 | Open decision 3 (owner): `asr.alignment` wording | "spoken words win", same as `captions.text_source` | same test | c261f29 |
| S1 | Setup branch policy (c2e3960): lock verification fields | every entry has `verification`, `verified_at`, `verified_by`, `verified_on`, `evidence`; the two production Whisper models and the two CTC models are `verified` with real repo evidence paths, `whisper-small` is `unverified`; checked with that branch's `_verify.py` (5 entries, no problems) | `Verification.test_every_lock_entry_carries_the_verification_fields` | c261f29 |
| S2 | Skill-tree branch (966a115): `qa.yaml` per skill | `skills/transcription/qa.yaml`, 9 items (pinned model, models on disk, word file, loops, WER/CER, deviation rate, required decisions, low confidence, GPU gate answer); limits are house keys only; validated with that branch's `build_qa_checklist.py --validate-all` (60 files, 0 errors) | `Verification.test_qa_yaml_names_real_scripts_and_house_keys_and_has_no_numbers` | c261f29 |
| W | Watcher branch gate (37387fc) | no merge; `gpu_gate.py` finds `skills/gpu-watch/scripts/gate.py` (third lookup path) or `VP_GPU_WATCH_CMD`, and accepts its exit 3 / `no_gpu`. Checked by hand against the real gate.py: no GPU on this box, answer `no_gpu`, exit 3 | `GpuGate.test_gpu_watch_branch_path_and_env_are_found_and_obeyed`, `test_watcher_no_gpu_answer_is_passed_through` | c261f29 |

## REVIEW_RESPONSE: the orchestrator's findings (MERGE AFTER) and the follow-up list
| # | Point | Answer | Test (tests/test_transcription.py) | Commit |
| --- | --- | --- | --- | --- |
| K-P1.1 | Box paths, red suite | fixed (see Course Producer P1.1); the true count is above | `Verification.test_no_box_paths_in_the_skill_docs` | c261f29 |
| K-P1.2 / 1 | NaN or Infinity timestamps pass QA and the normaliser | `missing_fields` flags a start, end or prob that is not a finite number; `asr_qa.py` fails the contract check; `normalize_words.py` raises, exit 2, writes nothing; a missing time is an error, not a KeyError | `KarimFixes.test_nan_inf_and_non_number_times_fail_qa_and_are_not_written_by_the_normaliser` | c261f29 |
| K-P1.3 / 2 | `--decisions` typos accepted; positional ids | values are exactly script, spoken or drop (`Script`, `nonsense`, empty, null all rejected), unknown ids and a non-object file are errors (exit 2, no output); ids are content based, `d@TIME-HASH6` | `KarimFixes.test_decisions_with_unknown_values_ids_or_shape_exit_nonzero_and_write_nothing`, `test_deviation_ids_are_content_based_and_survive_removing_another_deviation` | c261f29 |
| K-P2.1 / 4 | Misspelt watcher variable | your decision implemented: any `VP_GPU_*` name that is not known prints an error naming it (with a "did you mean") and answers hold, exit 75; never run, never CPU; documented in SKILL.md and the gate contract | `test_misspelt_vp_gpu_variable_is_a_loud_hold_never_a_run_or_cpu`, `test_misspelt_variable_through_the_clis_gives_75_with_the_name_on_stderr` | c261f29 |
| K-P2.2 / 9 | Watcher contract vs the real watcher | the watcher branch head I read (37387fc) has `scripts/gate.py` with exit 0 / 75 / 3 and JSON `decision`; its `gpu_gate.sh` also uses 75 and 3 (no 76 in that version; I read the source and ran gate.py on a box without a GPU: `no_gpu`, exit 3, through `gpu_gate.py`). The lookup only ever runs a `gate.py` (env, then the two repo paths), never `gpu_gate.sh`. Any other exit (76 included) is a watcher_error hold. No adapter was needed, so none was added | `test_watcher_lookup_prefers_the_gate_py_contract_never_the_shell_helper`, `GpuGate.test_gpu_watch_branch_path_and_env_are_found_and_obeyed` (fake watcher through a real subprocess) | c261f29 |
| K-P2.3 | `--dry-run` exit code | gate's code (see Course Producer P2.3) | `RunAsr.test_dry_run_exits_with_the_gates_code_and_loads_nothing` | c261f29 |
| K-P2.4 / 7 | QA output does not say the thresholds are interim | every result prints `interim thresholds (unmeasured first guesses...)` with the key list, and the report has `thresholds_interim` | `test_qa_output_and_report_say_which_thresholds_are_interim` | c261f29 |
| K-P2.5 / 5 | Audio end checked on the last list entry only | uses the maximum word end | `test_audio_end_uses_the_latest_word_end_not_the_last_list_entry` | c261f29 |
| K-P2.6 / 5 | Words without prob skipped | counted: listed, and the confidence check warns | `test_words_without_prob_are_a_warning_not_skipped` | c261f29 |
| K-P2.7 / 6 | Literals | beam from `asr.language_policy.decoding.beam_size`, retry from `asr.gate.default_retry_after_s`, new keys `asr.qa.zero_len_epsilon_s`, `overlap_tolerance_s`, `start_order_tolerance_s` (all in `asr.qa.unmeasured`) | `test_former_literals_come_from_the_house_file`, `test_beam_and_retry_defaults_follow_the_house_file` | c261f29 |
| K-P2.8 | `local-locked` only meant model.bin exists; ctc_align unverified | see Course Producer P1.2 and P1.2b | `RunAsr.*`, `CtcPinned.*` | c261f29 |
| K-P2.9 / 8 | `spoken_vs_script.py` crashes, exit 1 | malformed input (dict without words, `text` field, missing or string or NaN times, list of strings, blank word, empty ASR list, empty script, bad JSON, missing file) gives one `error:` line and exit 2; 1 is only "differs" with `--fail-on-diff`; the long key wins (`word` over `w`) like `words_schema` | `test_spoken_vs_script_malformed_input_is_exit_2_not_1`, `test_spoken_vs_script_long_key_wins_like_words_schema` | c261f29 |
| K-P2.10 | Positional ids | content based (see K-P1.3) | same as K-P1.3 | c261f29 |
| K-P2.11 / 10 | Smoke test weak | tone check stays; real-clip mode asserts nonzero words and QA exit 0; passes `--allow-unpinned` | `test_smoke_test_passes_the_override_and_has_a_real_clip_qa_assertion`, plus the real run above | c261f29 |
| K-P2.12 | Normaliser crash on missing times; out-of-order raw times | missing or non-finite times are a clear error (exit 2). Out-of-order raw times are still passed through unchanged, because they are evidence; `asr_qa.py` reports them (monotonic, within_audio) | same as K-P1.2 | c261f29 |
| M1 | Mutant: `gpu_gate` hold mapped to exit 0 | killed | `test_gpu_gate_cli_maps_decisions_to_exit_codes` | c261f29 |
| M2 | Mutant: `asr_qa` fail exit 0 | killed | `test_asr_qa_cli_exit_codes_fail_1_pass_0_unreadable_2` | c261f29 |
| M3 | Mutant: smear threshold or check | killed (above, at and below the limit) | `test_smear_check_and_its_threshold` | c261f29 |
| M4 | Mutant: short-word threshold | killed | `test_short_word_check_and_threshold` | c261f29 |
| M5 | Mutant: Latin share 0.8 to 0.99 | killed (90 percent fails, exactly 80 passes) | `test_latin_share_threshold_for_a_clip_decoded_as_arabic` | c261f29 |
| M6 | Mutant: empty input passes | killed (API and CLI exit 1) | `test_empty_input_never_passes`, `test_asr_qa_cli_exit_codes_*` | c261f29 |
| M7 | Mutant: Arabic folding removed | killed (alef variants, ta marbuta, alef maqsura, diacritics) | `test_arabic_letter_folding` | c261f29 |
| M8 | No test of the speech-rate warning | added, both directions | `test_speech_rate_warning_fires_both_ways` | c261f29 |

Not re-run: the orchestrator's 43-mutant harness (it is in his scratch folder); the seven survivors and the speech-rate check are covered by the tests above, each written to fail when its mutation is applied.

## Test evidence
- Full suite, `python3 -m unittest discover -s tests`, run on the tree of the fix commit: **298 tests, OK, 3 skipped** (the two optional smoke tests and the older skip). Round 1 was 245 tests with 1 FAIL (the box-path test), not "245 OK". Skill tests: 102 in `tests/test_transcription.py` (49 before). Logs under `.chaos-engine-state/logs/`: `transcription-r2-full-tests.log` (first run, 2 FAIL, both the box path in this file), `transcription-r3-final-tests.log` (the 298).
- Optional real-model smoke (`VP_ASR_SMOKE=1`, passes `--allow-unpinned`): tone mode (wiring) and real-clip mode (`VP_ASR_SMOKE_AUDIO=<local clip>`: nonzero words and `asr_qa.py` exit 0) both ran OK on the cloud box in round 2 (no GPU, faster-whisper 1.2.1, ctranslate2 4.8.4, CPU, `small`, a 20 s real Arabic clip, 12 s; log `transcription-r3-smoke.log`). With the engine check this box cannot produce a delivered transcription: ctranslate2 4.8.4 is not the pin.
- NOT verified: a real large-v3 run on the GPU workstation GPU through the gate and the pinned engine; the model downloads (hashes came from the Hugging Face API and from hashing the files once); the real watcher on a machine with a GPU (only the no-GPU answer was seen); the new WER/CER/deviation limits (first guesses, `asr.qa.unmeasured`).

## What the skill contains (unchanged layout)
`skills/transcription/{SKILL.md, MANIFEST-ENTRY.md, INSTALL.md, models.lock.json, qa.yaml}`, `scripts/{transcribe, gpu_gate, normalize_words, asr_qa, words_schema, fetch_asr_models}.py`, `references/`, `templates/`; house keys under `asr` in `shared/house-standards.json`; fixes to `spoken_vs_script.py` and `ctc_align.py`; card `captions-ar-en`, router row, README test list. Not touched: `asr_profile.py`, `transcribe_words.py`, the vp-revamp clone, the skill-tree, setup and watcher branches.

## Pushed back or decided differently
- Empty ASR input to `spoken_vs_script.py` is now an input error (exit 2) instead of one delete deviation: an empty transcript means a broken run, not a comparison.
- Glossary now applies to any script, not only Latin: an Arabic alias is the point of P2.5.
- `asr.gate.cpu_temp_required` (default true) exists so a machine with an unrecognised CPU sensor can be configured instead of holding forever; GPU temperature stays required.
- Lock entries: the two production Whisper models are marked verified for the model choice (evidence: the house file's measurements), the note says the revision and hash pins were not re-measured from those exact revisions.
- CER on texts over 6000 characters is an upper bound (block diff); fine for a gate, not a score.
- Watcher lease flags (`--lease --pid`) not adopted: an unknown flag could break other watchers; the contract is unchanged.

## Orchestrator (test automation): please check
1. The refusal matrix in `RunAsr` (no copy, wrong size, same-size corruption, wrong hash with the override, engine mismatch) and the marker cache rule (size every run, hash on first use or `--verify`, marker invalid after an mtime change).
2. The gate matrix in `GpuGate` (missing binary vs failing query vs unreadable temperature) and that `--dry-run` exit codes match.
3. `qa.yaml` against the skill-tree builder once that branch lands; and the lock against the setup branch's `check_ab_policy.py`.

## Course Producer (course producer, ASR user): please check
1. Does each of your findings have its fix and a test in the table?
2. Run `asr_qa.py --script` and `--deviations --require-decisions` on your real files and tell me which limits (all unmeasured) were false alarms or misses.
3. `--allow-unpinned` is the only way to run without a locked model; is that acceptable for course trials?

## Open decisions for the owner
1. Retire the legacy auto-CPU path (`transcribe_words.py` + `asr_profile.py`) or keep it for old episodes? Recommended: keep until the next episode, then make it a thin wrapper over this skill.
2. `anime-portrait-talking-rig/scripts/words.py` (CPU float32, `small.en`) bypasses the GPU gate. Move it to the gate?
3. CTC alignment needs torch, torchaudio and transformers, which no lock file pins. Pin them in the setup branch once versions are measured on the GPU workstation.
4. Merge the ASR entries of `models.lock.json` into the setup branch's lock when that lands, or keep this skill-local lock (the setup branch already scans skill-local locks).
(Decision 3 of round 1, the `asr.alignment` wording, and decision 6, the watcher CLI, are closed.)
