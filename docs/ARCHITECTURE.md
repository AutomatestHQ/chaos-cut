# Chaos Cut Architecture & Repository Layout

Detailed repository layout, skill map, brand overlay resolution, and test inventory for **Chaos Cut** (`v4.0.0`, Apache-2.0) by **[Automatest](https://www.automatest.org/)**.

- Overview & quickstart: [README.md](../README.md)
- Agent operating contract & guardrails: [AGENTS.md](../AGENTS.md)
- Level 0 task router: [SKILL.md](../SKILL.md)
- AI agent index: [llms.txt](../llms.txt)

## Brand Overlay Resolution Order

Chaos Cut ships brand-neutral. Production modes (`retro-shorts`, `automatest-shorts`, `automatest-training`) are generic output formats; brand rules, brand kits, logos, and presenter assets are loaded at runtime from an optional private brand overlay (see [skills/brand-overlay-loader/SKILL.md](../skills/brand-overlay-loader/SKILL.md)).

Lookup order:

1. `CHAOSCUT_BRAND_OVERLAY` (explicit overlay directory or brain root)
2. `AUTOMATEST_BRAIN_DIR` (private `AutomatestHQ/automatest-brain` checkout)
3. `CHAOSCUT_BRAND_OVERLAY_PATH` (one or more `<private-brain>/brand/<slug>` overlay directories or `<private-brain>` roots separated by the OS path separator, shared directly with `AutomatestHQ/chaos-engine`)

Run `python3 shared/scripts/brand_overlay.py --status` to inspect active resolution. With no overlay configured, runs stay 100% isolated on the neutral `shared/brand/brand.json` defaults with zero private repo or Google Drive dependencies.

## Repository Layout

```text
chaos-cut/
├── SKILL.md                                           # Top-level 3-mode router (zero em-dashes)
├── AGENTS.md                                          # Agent orchestration & verification contract
├── README.md                                          # Overview, quickstart & CLI reference
├── LICENSE                                            # Apache-2.0
├── pyproject.toml                                     # Dynamic CalVer (MAJOR=1)
├── assets/brand/                                      # Canonical Caliber v2.0 wide-header lockups (light/dark)
├── references/                                        # Shared SPDX, presenter clean-up & Digital Twin specs
├── cards/                                             # Level 1 media cards (cards/media-types) and Level 2 aspect cards (cards/aspects)
│   ├── aspects/
│   └── media-types/
├── skills/
│   ├── shorts-producer/                               # Shared 9:16 5-phase 42-46s viral engine & 17-pt QC
│   ├── anime-portrait-talking-rig/                    # Shared: CPU anime talking avatar (approved v4)
│   ├── anime-character-package/                       # Shared: anime character resource package spec, validator, timeline, fframes render (no text)
│   ├── ambient-background-package/                    # Shared: ambient animated background spec, validator, loop timeline, fframes render (no text), render QA
│   ├── tts-voice-clone-ab-tuning/                     # Shared: voice clone blind A/B, default Chatterbox Nano, fallback "V"
│   ├── meaning-first-dub-localization/                # Shared: meaning-first dub text, atempo 1.0
│   ├── expressive-voice-recording-script/             # Shared: expressive training-speech scripts
│   ├── gpu-job-on-shared-workstation/                 # Shared: workstation VRAM gate, pause/restore, rollback
│   ├── ai-generated-asset-provenance/                 # Shared: C2PA, terms, hidden provenance markers
│   ├── avatar-likeness-voice-acceptance/              # Shared: blind likeness and voice acceptance
│   ├── avatar-realistic-digital-twin/                 # Avatar family (a): photoreal twin, owner's choice only
│   ├── avatar-pixel-companion/                        # Avatar family (c): pixel companion / pixel companion sprites
│   ├── camera-moves/                                  # Shared: zoom, punch-in, angle cuts; rigid, capped, checked on the render
│   ├── pixel-transform-intro/                         # retro: Control v4 pixel dissolve + typed title card, face-safe
│   ├── motion-title-openers/                          # Handjet animated title opener, Arabic-safe, lint + frame checks
│   ├── no-source-documentary-broll/                   # B-roll or film with no real source: licensed stills, beat-table gate, one camera move
│   ├── motion-sfx-transitions/                        # SFX on the exact transition/reveal frame; Openverse licence gate, alignment + loudness checks
│   ├── earshot-sfx/                                   # Realistic foley, UI, whoosh and impact sounds rendered by code (earshot, MIT, pinned); install, render, check, licence row
│   ├── anime-art-upscale-x4/ anime-portrait-layer-split/ anime-viseme-timing/
│   ├── anime-drawn-mouth-set/ anime-motion-expression-timeline/   # Granular steps of family (b)
│   ├── voice-clone-lora-training/ tts-best-of-n-take-selection/ tts-blind-ab-test/  # Granular voice steps
│   ├── gpu-watch/                                     # GPU/thermal watcher, VRAM-lease scheduler, fan/power governor (any device)
│   └── workstation-gpu-session/                               # One GPU job on the GPU workstation next to llama-coder
├── shared/
│   ├── fonts/caliber-duo/                             # Verified Caliber Duo v1.0.0 subset (MIT OR OFL-1.1)
│   ├── luts/identity_hald_8.png                       # 512x512 Level-8 identity HaldCLUT base
│   ├── remotion/
│   │   ├── ActivePillCaption.tsx
│   │   ├── AutomatestShortComposition.tsx
│   │   └── AutomatestTrainingComposition.tsx
│   ├── scripts/
│   │   ├── 00_bootstrap_workstation_linux_mint.sh
│   │   ├── build_continuous_audio_bus.py
│   │   ├── enhance_and_matte_presenter.py
│   │   ├── episode_dag_runner.py
│   │   ├── gdrive_episode_lifecycle.py
│   │   ├── mediapipe_insightface_swap.py
│   │   ├── patch_ditto_liveportrait_mediapipe.sh
│   │   ├── podcast_voice_isolator.py
│   │   ├── prepare_episode_media.py
│   │   ├── prepare_presenter_matte_v3.py
│   │   ├── produce_unified_episode.py
│   │   ├── restore_and_relight_presenter.py
│   │   ├── digital_twin_runner.py
│   │   ├── trim_clean_broll_no_logos.py
│   │   └── video_producer_ctl.py
│   └── templates/
│       └── production_config.schema.json
├── tests/
│   ├── test_agy_lessons.py
│   ├── test_ambient_background_package.py
│   ├── test_ambient_real_motion_and_scope.py
│   ├── test_anime_character_package.py
│   ├── test_blind_ab_pack.py
│   ├── test_audio_bus_pan_50.py
│   ├── test_audio_overprocess_and_dereverb_qa.py
│   ├── test_audio_scripts_run.py
│   ├── test_automatest_brand_kit.py
│   ├── test_automatest_video_from_drive.py   # overlay lookup: skips only when the private overlay is absent
│   ├── test_avatar_voice_dub_skills.py
│   ├── test_backlog_mega_2026_12_14.py
│   ├── test_bgm_zen_48.py
│   ├── test_brand_logo_authenticity.py
│   ├── test_brand_overlay.py
│   ├── test_caliber_brand.py
│   ├── test_caliber_duo_fonts.py
│   ├── test_camera_fx.py
│   ├── test_captions_hyphen_51.py
│   ├── test_cards.py
│   ├── test_cleanup_models.py
│   ├── test_content_tracks.py
│   ├── test_curate_bilingual_corpus.py
│   ├── test_orchestrator_voice_avatar_skills.py
│   ├── test_mediapipe_swap.py
│   ├── test_models_lock_spdx.py
│   ├── test_tile_planner.py
│   ├── test_tile_drift_correction.py
│   ├── test_still_ingest_resample.py
│   ├── test_stage0_preconform_and_timeline_view.py
│   ├── test_beat_cache_closed_gop_splicer.py
│   ├── test_nle_otio_fcproj_roundtrip.py
│   ├── test_motion_bidi_determinism_lint_and_pixelfx_act.py
│   ├── test_beat_stutter_gate_and_pack_spdx_firewall.py
│   ├── test_render_scratch.py
│   ├── test_mgs_retro_followups.py
│   ├── test_motion_gen_skills.py
│   ├── test_no_duplicate_assets.py
│   ├── test_qwen4_voice_env_lessons.py
│   ├── test_repo_hygiene.py
│   ├── test_qa_checklist.py
│   ├── test_revamp_quality_tools.py
│   ├── test_review_round6.py
│   ├── test_workstation_bootstrap.py
│   ├── test_digital_twin_runner.py
│   ├── test_round8.py
│   ├── test_round9.py
│   ├── test_round9_orchestrator.py
│   ├── test_round10.py
│   ├── test_gpu_watch.py
│   ├── test_gpu_watch_protect.py
│   ├── test_gpu_strict_aux_134.py
│   ├── test_input_limited.py
│   ├── test_presenter_shake_gate.py
│   ├── test_matting_flicker.py
│   ├── test_matting_flicker_e2e.py
│   ├── test_mega_open_issues_108_109.py
│   ├── test_studio_av_denoise_speed_telemetry.py
│   ├── test_round10_producer.py
│   ├── test_round11.py   # round 11: matte flicker wired into qa_gate, RVM blocked in the lock, stream_matte device and revision pins, CI timeouts
│   ├── test_selfie_cam_restore.py
│   ├── test_character_video_denoise.py
│   ├── test_model_autofetch.py
│   ├── test_ffmpeg_guards_and_qa_fixes.py
│   ├── test_shift_left_preflight.py
│   ├── test_shift_left_mega.py
│   ├── test_shorts_screen_center_and_ep2_ep3_gates.py
│   ├── test_gms_cc_e1_cloud_media_guards.py
│   ├── test_drift_fixes_65.py
│   ├── test_drive_lifecycle_54.py
│   ├── test_english_dub_chain.py
│   ├── test_omg_field_skills.py   # field stage skills; OMG cards and b-roll fetchers via overlay lookup
│   ├── test_narration_render.py   # narration render recipe: chunk plan, lexicon, picks, long-file fallback, docs
│   ├── test_environment_preparation.py   # setup skill names bootstrap, fetch_models, doctor, FastDVDnet
│   ├── test_layout_face_boxes.py   # layout auto-fit uses head boxes, not inset matte boxes
│   ├── test_setup_selfcontained.py   # every import/tool declared; fetch_models + doctor + bootstrap
│   ├── test_setup_verification.py    # verified dates, update check, A/B replacement rule
│   ├── test_skill_export.py
│   ├── test_skill_router.py
│   ├── test_sonic_v2_lessons.py
│   ├── test_sonic_v3_prevention.py
│   ├── test_sprite_motion.py
│   ├── test_live_demo_hud_and_split_pane_safe_zone.py
│   ├── test_text_alignment.py
│   ├── test_transcription.py
│   ├── test_transcription_smoke.py
│   ├── test_typography.py
│   ├── test_speech_trim.py
│   ├── test_source_ingest.py
│   ├── test_harden_r3_edge_cases.py
│   ├── test_matte_edge_and_vram_sizing.py
│   ├── test_plan_stage_gate.py
│   ├── test_production_loop_inherited.py
│   ├── test_qa_plumbing_196.py
│   ├── test_split_headroom_coldopen.py
│   ├── test_audio_joint_and_caption_silence.py
│   ├── test_bitstream_color_and_oklab.py
│   ├── test_broll_neural_cc0.py
│   ├── test_broll_sourcing_precheck.py
│   ├── test_camera_c1_bidi.py
│   ├── test_cpu_fx_ops.py
│   ├── test_doc_book_lesson_planner.py
│   ├── test_episode_review_page.py
│   ├── test_listening_room_and_chunks.py
│   ├── test_llm_kv_slot_handoff.py
│   ├── test_script_contracts.py
│   ├── test_skills_discovery_contract.py
│   ├── test_sparse_overlay_compositor.py
│   ├── test_xml_and_timecode_fuzz.py
│   ├── test_pace_and_join_audit.py
│   ├── test_critic_hsv_compare.py
│   ├── test_dub_cue_manifest.py
│   ├── test_kinetic_sat.py
│   ├── test_loop_seam_gl.py
│   ├── test_ref_clip_selector.py
│   ├── test_rhythm_ranker.py
│   ├── test_silero_vad_fcpxml.py
│   ├── test_spectral_lut_skinhue.py
│   ├── test_sprite_breath_dhash.py
│   ├── test_sprite_ycbcr_dsp.py
│   ├── test_tts_knob_gate.py
│   ├── test_tts_licence_gate.py
│   ├── test_voicestudio_cache_split.py
│   ├── test_stage_gates_declaration.py
│   ├── test_training_walkthrough_29.py
│   ├── test_hidden_markers.py
│   ├── test_launch_video_qa.py
│   ├── test_stage_contract.py
│   ├── test_broll_fetch.py
│   ├── test_broll_retro_upscale.py
│   ├── test_render_contract.py
│   ├── test_anime_mouth_standard.py
│   ├── test_publish_gate.py
│   ├── test_episode_pack_contract.py
│   ├── test_evalopt_rubric_gate.py
│   ├── test_owner_gate_tooling.py
│   ├── test_owner_gate_harness.py
│   ├── test_ep1_distilled_gates.py      # Episode 1 stationary co-planar subtitle, SVG recall, stinger & TTS lexicon gates
│   ├── test_workstation_guards.py                   # Workstation hygiene & fail-closed preflight (E8, E9, S11, S12)
│   ├── test_fans_during_jobs.py                     # Sustained CPU/Runner.Worker thermal fan control, hysteresis, EC-gate alerts, rog-thermal-cap
│   ├── test_fail_closed_subchecks.py
│   ├── test_brief_to_mp4_contract_gate.py
│   ├── test_rehook_engine.py
│   ├── test_production_loop.py
│   ├── test_cartoon_creator_suite.py
│   ├── test_rapid_catalog_layout.py
│   ├── test_earshot_sfx.py
│   ├── test_qa_gate_bugfixes.py
│   ├── test_video_retrospective.py
│   ├── test_v2_2_git_first_workflow.py
│   ├── test_v3_0_unified_v2_enhancements.py
│   ├── test_video_producer_modes.py
│   ├── test_no_qissat_liba.py
│   ├── test_subtitles_and_voice_opt.py
│   ├── test_mega_perf_layers_studio_voice.py
│   ├── test_unified_wave_v4_2.py
│   ├── test_full_gpu_and_arch_mega.py
│   ├── test_motion_density.py
│   ├── test_retrospective_2026_12_18.py
│   ├── test_typst_vello_plates.py
│   ├── test_rust_supply_chain.py
│   ├── test_exact_otio_bridge.py
│   ├── test_commercial_safe_ctc_aligner.py
│   ├── test_matting_vram_and_spdx.py
│   ├── test_keyframe_evaluator.py
│   ├── test_licence_holds.py
│   ├── test_shot_router.py
│   ├── test_silero_onnx_vad.py
│   ├── test_vocal_dereverb.py
│   ├── test_backlog_mega_20261223.py
│   ├── test_cct_studio_enhancements.py
│   ├── test_sfx_sync_engine.py
│   ├── test_collage_explainer_engine.py
│   ├── test_skill_invocation_policy.py
│   ├── test_formula_v93.py
│   ├── test_icm_episode_bundle_gate.py
│   ├── test_creative_move_gate.py
│   ├── test_nvme_episode_kv_store.py
│   ├── test_voicestudio_dub_and_narration.py
│   ├── test_codegraph_remotion_impact_gate.py
│   ├── test_wiki_bundle_and_vfs.py
│   ├── test_motion_primitives_and_peak_gate.py
│   ├── test_seg_studio_comprehension_and_reach_gate.py
│   ├── test_render_undo_and_swarm_worktree.py
│   ├── test_media_supply_chain_cve_and_xml_gate.py
│   ├── test_auphonic_cleanroom_postprod.py
│   ├── test_omnivoice_smartfit_dub_and_passage_scorer.py
│   ├── test_reference_reel_style_engine.py
│   ├── test_diagram_story_remotion_bridge.py
│   ├── test_remotion_scene_registry_and_ae_gate.py
│   ├── test_youtube_packaging_virality_and_edl_correlator.py
│   ├── test_chaos3d_studio_engine.py
│   ├── test_motion_director_4act_choreographer.py
│   ├── test_render_pipeline_ontology_rca.py
│   ├── test_astryx_token_bleed_and_motion_spec_gate.py
│   ├── test_mobile_continuity_av_ingest_gate.py
│   ├── test_ocr_media_bundle_and_review_gate.py
│   ├── test_chaos_game_procedural_kit.py
│   ├── test_video_skill_capsule_and_prompt_gate.py
│   ├── test_queryable_scene_and_transcript_cut_engine.py
│   ├── test_grounded_transcript_span_and_hitl_viz.py
│   ├── test_bento_showcase_and_meshopt_lod_engine.py
│   ├── test_caliber_v21_remotion_and_before_after_card.py
│   ├── test_meshic_pattern_and_cold_open_engine.py
│   ├── test_pbr_3d_lookdev_and_tonemap_engine.py
│   ├── test_packaging_calver.py
│   ├── test_skills_127_contracts_e2e.py
│   ├── test_epic128_pcm_asr_bon_e2e.py
│   ├── test_epic129_caliber_remotion_e2e.py
│   ├── test_epic130_supply_chain_e2e.py
│   ├── test_epic131_gpu_scheduler_render_undo_e2e.py
│   ├── test_epic132_portable_export_and_pack_contract_e2e.py
│   ├── test_studio_byte_cap_proxy_and_gif_engine.py
│   ├── test_cinema_ou3d_and_surround_qc.py
│   ├── test_vr_spectator_broll_and_hud_plate_engine.py
│   ├── test_universal_safegrid_thumbnail_engine.py
│   ├── test_strata_studio_vram_lease_and_caption_guard.py
│   ├── test_studio_trace_dataset_and_caption_judge_gate.py
│   ├── test_multimodal_render_trajectory_and_eval_judge.py
│   ├── test_studio_done_gate_and_qa_tamper_guard.py
│   ├── test_studio_disney_12principles_remotion_gate.py
│   ├── test_wave_e_studio_guards_e2e.py
│   ├── test_epic149_offline_studio_e2e_tracecell_journey.py
│   ├── test_epic163_caliber_optical_and_pipeline_e2e.py
│   ├── test_heavy_build_lock.py
│   ├── test_studio_open_ui_keyframe_strip_and_palette_gate.py
│   ├── test_studio_tinyasr_hybrid_caption_and_qat_gate.py
│   ├── test_tdv_teaching_video_pipeline_fixes.py
│   ├── test_dashboard_media_qa_gate_exporter.py
│   ├── test_design_md_remotion_and_overlay_compiler.py
│   ├── test_studio_mcp_render_checkpoint_and_breaker_gate.py
│   ├── test_skill_evaluator_cut_gate.py
│   ├── test_cut_domain_packs_and_contracts.py
│   ├── test_uiux101_rapid_dictionary_and_bento_scene.py
│   ├── test_sub30s_twenty_terms_micro_explainer.py
│   ├── test_studio_release_exposure_and_safetensors_guard.py
│   ├── test_live_voice_guardrail_and_bpe_caption_governor.py
│   ├── test_bls_prerender_qa_and_beatgrid_engine.py
│   ├── test_bls_glb_digital_twin_rig.py
│   ├── test_egyptian_voice_quick_refiner_and_harakat_chunker.py
│   ├── test_webshot_cube_lut_scopes_and_nle_exporter.py
│   ├── test_webshot_nondestructive_overrides_and_bidi_guard.py
│   ├── test_webshot_shuffled_determinism_and_visual_prover.py
│   ├── test_shotcraft_segment_cache_and_nle_draft_exporter.py
│   ├── test_chimera_articulatory_prior_and_voiceqa_oracle.py
│   ├── test_console_recomp_widescreen_and_comparison_planner.py
│   ├── test_lastkv_hybrid_forcing_and_tile_scratch_governor.py
│   ├── test_dory2_elastic_loop_caption_and_cue_governor.py
│   ├── test_dual_sink_continuity_and_async_decode.py
│   ├── test_cut3_hardening.py
│   ├── test_deterministic_spring_and_chart_choreographer.py
│   ├── test_window_seat_callout_and_morph_planner.py
│   ├── test_chaoscut_kinetic_text_36_engine.py
│   ├── test_ux_pattern_split_explainer_compiler.py
│   ├── test_aib_interface_motion_foley.py
│   ├── test_remotion_unslop_wireframe_and_variant_gate.py
│   ├── test_unslop_before_after_story_and_split_wipe_planner.py
│   ├── test_tri_viewport_bento_microinteraction_stage.py
│   ├── test_postmux_echo_gate.py
│   ├── test_skh_studio_subskill_pack_and_ref_dedup_gate.py
│   ├── test_dashboard_showcase_choreographer.py
│   ├── test_studio_microgen_remotion_and_filtergraph_compiler.py
│   ├── test_fgs_triangle_3dgs_and_capture_rig.py
│   ├── test_fgs_a2f_ridge_and_bilingual_jali_60hz.py
│   ├── test_broll_and_transcript_hybrid_rag.py
│   ├── test_visual_context_asr_and_disentangled_dub_engine.py
│   ├── test_az_studio_stream_ingest_and_multiarch_lora_gate.py
│   ├── test_voicestudio_zero_stretch_dub_and_m4b_narration.py
│   ├── test_procedural_cinema_and_beatsync_pipeline.py
│   ├── test_procedural_media_eval_loop.py
│   ├── test_blood_rational_timeline_and_budget_gate.py
│   ├── test_blood_cpu_shader_lut_and_lufs_verifier.py
│   └── test_oss_demo_smoke.py
```

## Which Skill To Load

Script and audio in the owner's own voice ("draft a script in my voice and speaking style, then generate the audio with my approved voice clone"): [skills/brand-overlay-loader/SKILL.md](../skills/brand-overlay-loader/SKILL.md); the render scripts and the exact workstation command sequence are in [shared/scripts/narration_render/README.md](../shared/scripts/narration_render/README.md).

The Task Router table in the top-level [SKILL.md](../SKILL.md) maps every task type to the skill(s) to load and covers every `skills/*/SKILL.md` (checked by `tests/test_skill_router.py`).

<!-- BEGIN shorts-field-skills (additive) -->
## Field-tested stage skills

`skills/` also contains 21 brand-agnostic, single-purpose stage skills proven on rendered, reviewed episodes (voice-led 1080x1920 Shorts):
`brand-video-pipeline`, `brand-kit-manifest`, `voice-cleanup-loudness`, `loudness-mastering`, `aroll-edit-conform`, `presenter-matting`, `presenter-framing-vertical`, `word-captions-arabic-english`, `broll-fair-use-sourcing`, `asset-licences-log`, `retro-bgm-sfx`, `retro-sfx-synth`, `bgm-vocal-pocket-mix`, `remotion-vertical-short`, `short-cold-open`, `short-ending-freeze`, `end-card-stinger`, `video-qa-gate`, `external-review-triage`, `video-delivery-drive-and-publish`, `publish-metadata-preflight`.
Brand-specific overrides live in the private brand overlay ([skills/brand-overlay-loader/SKILL.md](../skills/brand-overlay-loader/SKILL.md)).
<!-- END shorts-field-skills -->

## Standard Way of Working

- Shared invariants for every mode: [references/house/standard-way-of-working.md](../references/house/standard-way-of-working.md)
- Agent working model: [references/house/agent-working-model.md](../references/house/agent-working-model.md)
- Aspect-card router index: [references/house/router.md](../references/house/router.md)
- House numbers: [shared/house-standards.json](../shared/house-standards.json)
- Setup & dependency locks: [docs/setup/INSTALL.md](setup/INSTALL.md), [docs/setup/PREREQUISITES.md](setup/PREREQUISITES.md), [docs/setup/DEPENDENCY-POLICY.md](setup/DEPENDENCY-POLICY.md), [docs/setup/ACCOUNTS.md](setup/ACCOUNTS.md)
