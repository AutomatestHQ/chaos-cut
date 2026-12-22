# Accounts and secrets (names only)

No secret value ever goes into this repo, a commit, a log or a chat. Store them where each tool keeps them (its own config under `~`, a keyring, or a connector).
`gitleaks` runs in CI on every push.

| Account | Needed for | Required | How to set up | Secret names |
|-|-|-|-|-|
| GitHub | clone, push branches, PRs | yes | `gh auth login` (HTTPS, browser device flow), or add an SSH key to GitHub. Non-interactive only: export `GH_TOKEN` in the shell, never in a file in the repo | `GH_TOKEN` (optional) |
| Google Drive | pull raw takes, deliver renders ([video-delivery-drive-and-publish](../../skills/video-delivery-drive-and-publish/SKILL.md)) | for delivery | 1. Google Cloud console: create a project, enable the Drive API. 2. OAuth consent screen: External, add yourself, then **Publish app** (In production) so refresh tokens do not expire after 7 days. 3. Credentials > OAuth client ID > Desktop app. 4. `rclone config` > new remote named `gdrive`, type `drive`, paste the client id and secret only into rclone's prompt, scope `drive`, finish the browser sign-in. 5. Check: `rclone lsd gdrive:`. Back up `~/.config/rclone/rclone.conf` privately; never commit it. `gdrive_episode_lifecycle.py --client-secret/--token-file` take paths outside the repo | `rclone.conf` (file), `client_secret*.json` (file) |
| HeyGen | optional hosted avatar / translation | no | HeyGen account; the API key lives only in the HeyGen connector. Every paid job needs the owner's explicit yes | `HEYGEN_API_KEY` (connector-managed) |
| Hugging Face | model downloads | no | everything in models.lock.json is public; `hf auth login` only raises rate limits | `HF_TOKEN` (optional) |
| Google AI (Gemini) | agent tooling on the workstation (opencode), not the pipeline | no | export in the shell profile; agy (Antigravity CLI) stays signed in with the Google account instead of a key | `GEMINI_API_KEY` |
| YouTube / TikTok | publishing | no | manual upload by the owner; nothing in the repo publishes. Never publish without the owner's explicit yes | none |
| Remotion | company licence when the team exceeds 3 people | no | https://remotion.pro | none |
| ChaosEngine harness | agent workflow only | no | owner installs the user-level payload (agents' AGENTS.md); not needed to run the pipeline by hand | none |

Private, non-downloadable inputs (fetch from the owner's Drive, never commit): the owner's voice reference `ref/c09.wav` (sha256 in models.lock.json `not_downloadable`), raw takes, and the fallback V LoRA. Status checked read-only on 2026-12-14: the reference has an exact copy (same md5) at `Video-Producer-Twin-Handoff/voice_ref_en_c09_mohab_real.wav` in the owner's Drive; **no copy of the V LoRA adapter exists on Drive** and the ROG has no backup job (details and a recommended encrypted backup: `skills/mohab-voice-narration/references/voice-asset-backup.md`).
