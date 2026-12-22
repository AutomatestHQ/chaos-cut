# QA checklist: Automatest anime Short (before showing any render)

This list is **built, not written**. Every skill a video uses declares its own QA items in its `qa.yaml` (schema: [docs/skill-map/QA_SCHEMA.md](../../docs/skill-map/QA_SCHEMA.md)); the builder merges the base gate (`skills/video-qa-gate`, always included) with the items of each skill in the plan's `skills_used`, keeps only the items whose feature conditions hold for this plan (a sprite, mixed-script captions, an anime character, a GPU job and so on), de-duplicates, and resolves every limit from `shared/house-standards.json`.

```bash
python3 shared/scripts/build_qa_checklist.py --plan <episode>/plan/plan.yaml \
  --out-md <episode>/plan/QA_CHECKLIST.generated.md --out-json <episode>/plan/qa_checklist.json
```

- Rebuild whenever `skills_used`, `features` or the beats change (a beat that adds a sprite adds the sprite items).
- Walk the generated markdown top to bottom before showing any render: mechanical items give the command and the pass condition, manual items give how to check and what evidence to keep. A render is shown only after every box is ticked, or its failure is written next to it; blockers can never be waved through.
- The JSON is for tools: `items[].id`, `kind`, `severity`, `check`, `thresholds` (already resolved to values) and `sources` (which skills asked for the item).
- Skills still pending (not merged yet) are listed as warnings in the output; their items appear once they register a `qa.yaml`.
- Generated files stay in the episode workspace; they are not committed to the template.
