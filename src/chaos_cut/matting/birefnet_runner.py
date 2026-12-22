"""Gated BiRefNet/BEN2 runner. Unit tests inject a fake backend; production stays fail-closed."""
from __future__ import annotations

from .model_gate import assert_model_allowed

DEFAULT_REPO = "ZhengPeng7/BiRefNet_lite-matting"


def load_matter(repo: str = DEFAULT_REPO, *, revision: str | None = None, backend=None):
    spec = assert_model_allowed(repo, revision=revision or None, trust_remote_code=False)
    if backend is None:
        raise RuntimeError("neural matting backend is required; silent CPU fallback is refused")
    return {"spec": spec, "backend": backend}


def run_matte(image, *, repo: str = DEFAULT_REPO, backend=None):
    loaded = load_matter(repo, backend=backend)
    return loaded["backend"](image)
