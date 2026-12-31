<div align="center">

<p align="center">
  <a href="https://github.com/AutomatestHQ/chaos-cut#gh-light-mode-only"><img src="assets/brand/chaos-cut-lockup-light.svg#gh-light-mode-only" alt="Chaos Cut" width="263" height="72"></a><a href="https://github.com/AutomatestHQ/chaos-cut#gh-dark-mode-only"><img src="assets/brand/chaos-cut-lockup-dark.svg#gh-dark-mode-only" alt="Chaos Cut" width="263" height="72"></a>
  <br>
  <sub>by <a href="https://www.automatest.org/"><strong>Automatest</strong></a></sub>
</p>

<p align="center">
  <strong>Commercial-safe AI video engine.</strong><br>
  Modular <code>v4.0.0</code> studio pipeline for 6 GB VRAM Linux workstations using ffmpeg, permissive open-source AI, fframes, Motion Canvas, and Remotion.
</p>

<p align="center">
  <a href="https://github.com/AutomatestHQ/chaos-cut/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/AutomatestHQ/chaos-cut/ci.yml?branch=main&style=flat-square&labelColor=0F172A&label=ci" alt="CI"></a>
  <a href="docs/brand/BRAND.md"><img src="https://img.shields.io/badge/design-Caliber%20v2.1-C4162A?style=flat-square&labelColor=0F172A" alt="Caliber Design System v2.1"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-526378?style=flat-square&labelColor=0F172A" alt="License: Apache-2.0"></a>
  <a href="https://www.automatest.org/"><img src="https://img.shields.io/badge/ecosystem-Automatest-00335C?style=flat-square&labelColor=0F172A" alt="Automatest Ecosystem"></a>
</p>

<p align="center">
  <a href="https://raw.githubusercontent.com/AutomatestHQ/.github/81038a2463cdfbf7af0df011f43d6778f7169019/profile/assets/heroes/chaos-cut/hero-light.gif#gh-light-mode-only"><img src="https://raw.githubusercontent.com/AutomatestHQ/.github/81038a2463cdfbf7af0df011f43d6778f7169019/profile/assets/heroes/chaos-cut/hero-light.gif#gh-light-mode-only" alt="Chaos Cut live workflow demo" width="820" height="461"></a><a href="https://raw.githubusercontent.com/AutomatestHQ/.github/81038a2463cdfbf7af0df011f43d6778f7169019/profile/assets/heroes/chaos-cut/hero-dark.gif#gh-dark-mode-only"><img src="https://raw.githubusercontent.com/AutomatestHQ/.github/81038a2463cdfbf7af0df011f43d6778f7169019/profile/assets/heroes/chaos-cut/hero-dark.gif#gh-dark-mode-only" alt="Chaos Cut live workflow demo" width="820" height="461"></a>
</p>

</div>

**Chaos Cut** (formerly *Video Producer*) builds `1080x1920` Shorts and `1920x1080` training broadcasts within a `<= 4.8 GB` RTX 3060 stage ceiling, combining **ffmpeg**, **100% permissive open-source AI** (`MIT`, `Apache-2.0`, `BSD-3-Clause`, `LGPL-2.1+`), **fframes**, **Motion Canvas**, and **Remotion**.

Part of the **[Automatest](https://www.automatest.org/)** engineering and creator suite alongside **[Chaos Engine](https://github.com/AutomatestHQ/chaos-engine)**, **[Chaos Control](https://github.com/AutomatestHQ/chaos-control)**, **[Chaos Terminal](https://github.com/AutomatestHQ/chaos-terminal)**, and **[SHAFT Engine](https://github.com/AutomatestHQ/shaft)**.

**For AI Agents:** [llms.txt](llms.txt) · [AGENTS.md](AGENTS.md) · [Automatest Docs Portal](https://docs.automatest.org/llms.txt)

```mermaid
flowchart LR
  A["Ingest + ASR"] --> B["Clean + Matte<br/>(6 GB VRAM cap)"]
  B --> C["Brand Overlay<br/>(Optional)"]
  C --> D["Compose<br/>(Remotion / fframes)"]
  D --> E["Audio Bus<br/>+ SPDX Gate"]
  E --> F["17-pt QA<br/>+ Delivery"]
```

## Quickstart

### Deterministic (1-liner)

```bash
git clone https://github.com/AutomatestHQ/chaos-cut.git && bash chaos-cut/scripts/setup/bootstrap.sh --profile minimal --dry-run
```

<details>
<summary>Setup profiles &amp; Windows WSL2 note</summary>

- Ubuntu/Debian first; on Windows run the same command inside WSL2 (see [docs/setup/INSTALL.md](docs/setup/INSTALL.md) for Fedora, Arch, macOS, and WSL2).
- One entry point: `scripts/setup/bootstrap.sh --profile minimal|gpu|extras|all [--dry-run] [--allow-sudo]`
- Models, binaries, fonts (sha256-verified): `python3 scripts/setup/fetch_models.py --profile <p>`
- Check everything: `python3 scripts/setup/doctor.py --profile <p>` (PASS/FAIL with a one-line fix)
- Full inventory: [docs/setup/PREREQUISITES.md](docs/setup/PREREQUISITES.md) and [docs/setup/ACCOUNTS.md](docs/setup/ACCOUNTS.md)

</details>

### Agentic (1-liner)

```text
Clone https://github.com/AutomatestHQ/chaos-cut.git, inspect my OS, run `bash chaos-cut/scripts/setup/bootstrap.sh --profile minimal --dry-run`, then check `python3 chaos-cut/scripts/setup/doctor.py --profile minimal` before installing anything or committing secrets.
```

## Brand-Neutral Engine With Optional Brand Overlays

Chaos Cut ships brand-neutral. Production modes are generic output formats; brand rules, brand kits, logos and presenter assets are loaded at runtime from an optional private brand overlay (see [skills/brand-overlay-loader/SKILL.md](skills/brand-overlay-loader/SKILL.md)).

| Mode | Resolution / FPS | Skill Modules | Brand rules |
| :--- | :--- | :--- | :--- |
| **`retro-shorts`** | `1080x1920` (`9:16`, `30 fps`) | `skills/shorts-producer` + `skills/brand-overlay-loader` | retro pixel style pack; brand details come from the overlay |
| **`automatest-shorts`** | `1080x1920` (`9:16`, `30 fps`) | `skills/shorts-producer` + `skills/brand-overlay-loader` | brand details come from the overlay |
| **`automatest-training`** | `1920x1080` (`16:9`, `30 fps`) | `skills/brand-overlay-loader` | brand details come from the overlay |

Overlay lookup order (`CHAOSCUT_BRAND_OVERLAY` -> `AUTOMATEST_BRAIN_DIR` -> `CHAOSCUT_BRAND_OVERLAY_PATH`) is documented in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#brand-overlay-resolution-order). Run `python3 shared/scripts/brand_overlay.py --status` to inspect active resolution; with no overlay configured, runs stay 100% isolated on neutral `shared/brand/brand.json` defaults.

## Architecture & Skill Routing

The full repository layout tree, core skill map (full 74-skill router in [SKILL.md](SKILL.md)), shared Remotion/Python controllers, 21 field-tested stage skills, and all 220 unit test files live in **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

| Area | Entry Point | Notes |
| :--- | :--- | :--- |
| **Full Layout & Tests** | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Directory tree, script inventory, 21 field-tested stage skills, 220 `tests/test_*.py` files |
| **Level 0 Task Router** | [SKILL.md](SKILL.md) | Maps every task type to Level 1 media cards, Level 2 aspect cards, and `skills/*/SKILL.md` |
| **Owner Voice Narration** | [shared/scripts/narration_render/README.md](shared/scripts/narration_render/README.md) | Workstation render sequence via [skills/brand-overlay-loader/SKILL.md](skills/brand-overlay-loader/SKILL.md) |
| **Motion & SFX Modules** | `skills/camera-moves/`, `skills/pixel-transform-intro/`, `skills/earshot-sfx/` | Rigid capped camera moves, stepped 8-bit dissolve intro, MIT-licensed procedural foley/SFX |

## Common CLI Commands

```bash
# 1. Inspect registered production modes (including neutral aliases tech-shorts & studio-training)
python3 shared/scripts/video_producer_ctl.py list-modes

# 1b. Zero-asset CPU demo & custom brand overlay scaffolding
python3 shared/scripts/produce_unified_episode.py demo --out /tmp/demo-short.mp4 --duration-sec 5
python3 shared/scripts/produce_unified_episode.py init-brand --out /tmp/acme-brand --id acme --name "Acme Studio"

# 2. Compose script-synced Zen-Automation meditation music prompt
python3 shared/scripts/video_producer_ctl.py compose-music-prompt --mode automatest-shorts --script "ازاي تمنع flaky tests في CI/CD pipeline"

# 3. Route 9:16 stress words (100%) vs. technical keywords (50/50 y=960 split)
python3 shared/scripts/video_producer_ctl.py plan-beats --mode automatest-shorts --beats-json '[{"text":"أكبر غلطة في الإختبارات","durationSec":3.2},{"text":"بناء clean locator architecture في CI/CD pipeline","durationSec":4.0,"logos":[]}]'

# 4. Direct 16:9 4-state studio training broadcast with Live Scope HUD & 0% PiP subtitle overlap
python3 shared/scripts/video_producer_ctl.py plan-training --chapter 2 --topic "ThreadLocal WebDriver Parallel Execution" --segments-json '[{"kind":"intro","text":"ليه بنحتاج ThreadLocal مع WebDriver؟"},{"kind":"live_code","text":"تشغيل mvn test جوه JUnit 6 @Test","bottomRightBusy":true}]'

# 5. Enforce mentioned-only third-party tool/console logo firewall
python3 shared/scripts/video_producer_ctl.py audit-logos --transcript "النهارده هنتكلم عن Selenium WebDriver" --logos Selenium

# 6. Validate Brand v1.1 single-span <bdi> mixed-script Arabic/Latin captions
python3 shared/scripts/video_producer_ctl.py validate-bidi --html '<span>أهم خطوة في الـ <bdi dir="ltr">test automation</bdi> السليم</span>'

# 7. Run SPDX commercial license audit & unit test suite
python3 shared/scripts/digital_twin_runner.py audit-licenses
python3 -m unittest discover -s tests -v
```

## Documentation & Governance

- **Architecture & Layout:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Agent Contract & Guardrails:** [AGENTS.md](AGENTS.md)
- **AI Agent Index:** [llms.txt](llms.txt)
- **Setup & Profiles:** [docs/setup/INSTALL.md](docs/setup/INSTALL.md), [docs/setup/PREREQUISITES.md](docs/setup/PREREQUISITES.md), [docs/setup/DEPENDENCY-POLICY.md](docs/setup/DEPENDENCY-POLICY.md), [docs/setup/ACCOUNTS.md](docs/setup/ACCOUNTS.md)
- **Standard Way of Working:** [references/house/standard-way-of-working.md](references/house/standard-way-of-working.md)
- **House Numbers:** [shared/house-standards.json](shared/house-standards.json)
- **Brand System:** [docs/brand/BRAND.md](docs/brand/BRAND.md) (Caliber Design System v2.1)
- **License & Security:** [LICENSE](LICENSE) (Apache-2.0), [SECURITY.md](SECURITY.md), [CONTRIBUTING.md](CONTRIBUTING.md)
