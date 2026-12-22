# Sources and what is not verified

Read 2026-12-12 on official pages (see `evidence` in `shared/house-standards.json` `publish_gate`):
- Copyright claim blocks a Short over one minute; vertical videos up to 3 minutes are Shorts since 2024-10-15: support.google.com/youtube/answer/13053317 and /13486873.
- Ad suitability, graphic game violence in the thumbnail or first seconds: support.google.com/youtube/answer/10291745.
- Auto-dub on by default for eligible creators, review or manual publish, own track needs the auto dub of that language deleted: support.google.com/youtube/answer/15569972 and /13338784.
- AI disclosure scope, own-voice clone exception: support.google.com/youtube/answer/14328491. digitalsourcetype URIs: IPTC Photo Metadata user guide (iptc.org).
- Publisher rows: URLs and read dates are in `publisher-policies.json`.

Not verified (do not state as fact):
- The 73 percent MENA figure in the gap analysis.
- Whether Egyptian Arabic is supported by YouTube auto-dub.
- The MP4 XMP `uuid` box is built from the XMP specification and was never read by ExifTool or YouTube here; the gate verifies it with its own reader only.
- Survival of any embedded mark through YouTube's re-encode.
- Remedy's and Xbox's rules on ad revenue; Bandai Namco's policy (FromSoftware row is region-limited); whether Nintendo's "individual consumers" wording fits the channel.
- The rule that a Short over 60 s with any third-party music fails is deliberately conservative.
- c2patool and AudioSeal were not installed or run.
- The flash screen is not calibrated against PEAT; on the first real renders (ep01 draft, ep02 final) it fails, and the cause (camera shake or glitch effect versus a false positive) is undecided.
