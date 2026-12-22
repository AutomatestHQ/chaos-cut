"""Shared helpers for scripts/setup: load the lock files, expand target dirs, select by profile."""
import json
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEPS = REPO / "docs" / "setup" / "dependencies.json"
LOCK = REPO / "docs" / "setup" / "models.lock.json"
PROFILES = ("minimal", "gpu", "extras")

DEFAULT_DIRS = {
    "VP_MODELS_DIR": "~/.local/share/video-producer/models",
    "VP_TOOLS_DIR": "~/.local/share/video-producer/tools",
    "VP_BIN_DIR": "~/.local/bin",
    "VP_FONTS_DIR": "~/.local/share/fonts/video-producer",
    "TORCH_HOME": "~/.cache/torch",
}


def load(path=None):
    return json.loads(Path(path or LOCK).read_text(encoding="utf-8"))


def load_deps(path=None):
    return json.loads(Path(path or DEPS).read_text(encoding="utf-8"))


def expand(template: str, env=None) -> Path:
    env = dict(os.environ if env is None else env)
    out = template
    for key, default in DEFAULT_DIRS.items():
        out = out.replace("$" + "{" + key + "}", env.get(key) or default)
    p = Path(os.path.expanduser(out))
    return p if p.is_absolute() else REPO / p


def entries(lock):
    for section in ("models", "binaries", "fonts"):
        for e in lock.get(section, []):
            yield section, e


def selected(lock, profile="minimal", only=None):
    """profile 'all' = everything (excluding opt_in_flag entries); 'gpu' includes minimal; 'extras' = extras only; only = explicit ids."""
    want = {"minimal": {"minimal"}, "gpu": {"minimal", "gpu"}, "extras": {"extras"},
            "all": set(PROFILES)}[profile]
    for section, e in entries(lock):
        if only:
            if e["id"] in only:
                yield section, e
        elif want & set(e.get("profiles", [])) and not e.get("opt_in_flag"):
            yield section, e


def platform_tag():
    import platform
    s = platform.system().lower()
    m = platform.machine().lower().replace("amd64", "x86_64").replace("aarch64", "arm64")
    return f"{s}-{m}"
