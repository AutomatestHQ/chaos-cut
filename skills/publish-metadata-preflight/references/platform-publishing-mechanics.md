# Platform publishing, scheduling, and browser mechanics

Distilled from cross-platform publishing practice (YouTube, TikTok, LinkedIn, Facebook). For **external platform publishing** (separate from immediate private Google Drive delivery), never publish, schedule, or edit live posts without the owner's explicit yes naming the channel and final text.

## Pre-composer checks
- **Length caps:** Verify platform character limits (for example LinkedIn 3,000 characters, YouTube title limit) before opening the composer, not after.
- **Formatting & facts:** No raw markdown or backticks in platform composers. Verify every date, count, and claim against the project's source of truth; a mismatch blocks the post. Do not invent signature or "written-by" lines unless the owner provided the exact wording.
- **Identity & native distribution:** Post from the account/page the owner named; after any page-identity switch, switch back to the default profile and confirm. Skip excluded groups/pages. Upload videos/reels natively on each platform rather than posting cross-platform links unless the owner asks for a link post.

## YouTube upload and metadata verification
- Default external platform visibility is **Private** (for YouTube Checks / `publish-gate` pre-public) or **Unlisted** unless the owner explicitly requests otherwise, with title, description, and thumbnail set (does not alter private Google Drive delivery).
- Verify post-upload with the YouTube oEmbed endpoint (HTTP 200) and `i.ytimg.com/vi/<id>/maxresdefault.jpg` (HTTP 200) once Unlisted/Public (verify Private uploads inside Studio). A "still checking your content" notice right after upload is normal.
- **Metadata edits:** Back up the existing title and description before editing. Note that an active YouTube title A/B test can block title edits.
- **Replacing a Short:** YouTube cannot swap an already-uploaded Short's video file in place. Only after the owner explicitly says OK: upload the fixed Short, schedule it, and delete the old one.
- **Account re-verification:** If YouTube Studio or another surface shows "Verify that it's you" mid-task, stop and hand the screen to the owner for that step only, then resume the same draft (do not re-upload; never enter passwords, OTPs, or passkeys yourself).

## Scheduling rules
- **Check the scheduler's timezone first, every time.** Platform UIs may display US Pacific, US Eastern, or another zone instead of the owner's local timezone. Convert from the owner's timezone through UTC to the UI's displayed zone (accounting for both local and US DST transitions) and read the confirmation back in the owner's timezone before saving.
- Use each platform's **native scheduler only** (set up in the same session; never a recurring bot post-later routine). If a platform cannot attach a first comment at schedule time, plan a single one-shot follow-up after go-live.
- Record each scheduled slot (date, owner timezone, platform, post ID) in one shared list. On platforms where duplicate scheduled posts cannot be told apart, delete the old scheduled post first (with owner OK) before creating the replacement.

## Browser, UTF-8 serving, and clipboard mechanics
- **Serve drafts with explicit UTF-8 charset:** Plain `python -m http.server` can serve UTF-8 Arabic text as mojibake; always set `charset=utf-8` on one agreed local port.
- **One browser task at a time:** Parallel browser/computer-use tasks fight over window focus and the clipboard. Close stale tabs and hard-reload served text before copying so a cached tab cannot publish an outdated draft.
- **Clipboard readback:** After every copy, verify the clipboard's first line, last line, and hashtag/signature count against the source file before pasting or saving.
- **Never type Arabic with `xdotool`** - it garbles Arabic script.
- **LinkedIn:** Pasting can strip newlines and reorder mixed Arabic/English lines. Enter text line by line with `insertText` + `Shift+Enter`, read the composer back, hide the link preview when attaching an image, confirm link placement (first comment vs body) with the owner, and screenshot the live post.
- **Facebook:** Confirm link placement (commonly in body) and verify the audience selector on every post (it may default to "Only me"; do not change the account default unless asked).
- **After publishing:** Screenshot the live post and record its URL. Edit text fixes in place where supported; for media that cannot be swapped in place, stop pending tasks and only delete/repost with owner approval while engagement is near zero.
