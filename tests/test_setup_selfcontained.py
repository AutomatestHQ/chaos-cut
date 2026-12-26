"""Self-contained setup: every dependency is declared, the lock is complete, fetch_models and doctor behave.

Completeness rules (fail on undeclared deps):
- every third-party top-level import in a git-tracked .py file is in docs/setup/dependencies.json import_names;
- every external tool on the WATCHLIST that a tracked script invokes is declared as a binary;
- every font family named in a brand kit (fonts.*) or a Remotion fontFamily is in models.lock.json fonts.
"""
import ast
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "setup"))
import _lock  # noqa: E402

DEPS = _lock.load_deps()
LOCK = _lock.load()

WATCHLIST = {
    "ffmpeg", "ffprobe", "sox", "rubberband", "git", "gh", "rclone", "node", "npm", "npx", "cargo", "rustc", "rustup",
    "rhubarb", "nvidia-smi", "nvcc", "powerprofilesctl", "asusctl", "supergfxctl", "sensors", "systemctl", "systemd-run",
    "yt-dlp", "uv", "uvx", "deep-filter", "chromium", "google-chrome", "docker", "flock", "setsid", "jq", "bc", "curl",
    "fc-list", "fc-cache", "fc-match", "gitleaks", "clang", "pkg-config", "magick", "convert", "inkscape", "tesseract",
    "mediainfo", "exiftool", "aria2c", "xvfb-run", "pdftoppm", "wget", "pytest", "python3",
}


def tracked(pattern):
    out = subprocess.run(["git", "ls-files", pattern], cwd=REPO, capture_output=True, text=True).stdout.split()
    return [REPO / p for p in out if (REPO / p).is_file()]


def declared_imports():
    names = set()
    for it in DEPS["items"]:
        names.update(it.get("import_names", []))
    return names


def declared_binaries():
    names = set()
    for it in DEPS["items"]:
        names.update(it.get("binaries", []))
    for _, e in _lock.entries(LOCK):
        if e.get("bin"):
            names.add(Path(e["bin"]).name)
        for f in e.get("files", []):
            if f.get("chmod") or e.get("chmod"):
                names.add(Path(f["path"]).name)
    return names


def local_modules():
    mods = {p.stem for p in tracked("*.py")}
    mods.update(p.parent.name for p in tracked("*__init__.py"))
    # Optional private brand-overlay local modules (moved to automatest-brain; not third-party PyPI deps)
    mods.update({"apply_timing", "rhythm_ranker"})
    return mods


def third_party_imports():
    std = set(sys.stdlib_module_names) | {"__future__"}
    local = local_modules()
    found = {}
    for p in tracked("*.py"):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [node.module]
            for m in mods:
                top = m.split(".")[0]
                if top not in std and top not in local:
                    found.setdefault(top, set()).add(str(p.relative_to(REPO)))
    return found


def used_watch_binaries():
    used = {}
    for p in tracked("*.sh") + tracked("*.yml"):
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            for seg in re.split(r"\|\||&&|[|;]|\$\(|" + chr(96) + r"|\brun:\s", s):
                w = seg.strip().split()
                while w and ("=" in w[0] or w[0] in ("sudo", "exec", "time", "if", "then", "elif", "while", "until", "do", "!", "nice", "timeout", "env", "command", "{", "(", "-", "else")):
                    w = w[1:]
                    while w and w[0].startswith("-") and len(w) > 1:
                        w = w[1:]
                if w:
                    name = w[0].strip("'\"")
                    if name in WATCHLIST:
                        used.setdefault(name, set()).add(str(p.relative_to(REPO)))
    for p in tracked("*.py"):
        t = p.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"(?:\[\s*|shutil\.which\(\s*)[\"']([a-z0-9_.-]+)[\"']", t):
            if m.group(1) in WATCHLIST:
                used.setdefault(m.group(1), set()).add(str(p.relative_to(REPO)))
    return used


class Completeness(unittest.TestCase):
    def test_scripts_package_is_recognized_as_local_module(self):
        self.assertIn("scripts", local_modules())

    def test_every_third_party_import_is_declared(self):
        missing = {k: sorted(v)[:3] for k, v in third_party_imports().items() if k not in declared_imports()}
        self.assertEqual(missing, {}, "add these imports to docs/setup/dependencies.json (import_names) with a pin and licence")

    def test_every_watchlisted_tool_used_is_declared(self):
        missing = {k: sorted(v)[:3] for k, v in used_watch_binaries().items() if k not in declared_binaries()}
        self.assertEqual(missing, {}, "declare these tools in docs/setup/dependencies.json (binaries)")

    def test_every_brand_kit_font_is_locked(self):
        import doctor
        fams = set()
        for kit in doctor.brand_kit_files():
            fams.update(doctor.font_families(json.loads(kit.read_text(encoding="utf-8"))))
        for p in tracked("*.tsx"):
            for m in re.finditer(r"'([A-Z][A-Za-z0-9 ]+)'", p.read_text(encoding="utf-8")):
                if re.search(r"fontFamily[^\n]{0,120}'" + re.escape(m.group(1)) + "'", p.read_text(encoding="utf-8")):
                    fams.add(m.group(1))
        locked = {e["family"].lower() for e in LOCK["fonts"]}
        self.assertEqual(sorted(f for f in fams if f.lower() not in locked), [], "add these fonts to models.lock.json fonts[] (source, sha256, licence)")


class LockIntegrity(unittest.TestCase):
    def test_entries_complete(self):
        ids = [e["id"] for _, e in _lock.entries(LOCK)]
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        for _, e in _lock.entries(LOCK):
            self.assertTrue(e.get("licence"), e["id"])
            self.assertTrue(set(e.get("profiles", [])) <= set(_lock.PROFILES), e["id"])
            if e.get("unresolved") or e.get("kind") == "system-font":
                continue
            self.assertIn("target_dir", e, e["id"])
            self.assertTrue(e["files"], e["id"])
            for f in e["files"]:
                self.assertTrue(f["url"].startswith("https://"), (e["id"], f["path"]))
                if (f.get("size") or 0) > 10_000_000:
                    self.assertRegex(f.get("sha256") or "", r"^[0-9a-f]{64}$", (e["id"], f["path"]))
            if e.get("kind") == "hf":
                self.assertRegex(e["revision"], r"^[0-9a-f]{40}$", e["id"])

    def test_dependency_items_complete(self):
        for it in DEPS["items"]:
            if it["layer"] == "env":
                self.assertIn("purpose", it)
                continue
            for k in ("version", "licence", "install", "used_by", "profiles"):
                self.assertIn(k, it, (it["id"], k))

    def test_no_secret_values(self):
        text = (REPO / "docs/setup/dependencies.json").read_text() + (REPO / "docs/setup/models.lock.json").read_text()
        for pat in ("gh" + r"p_[A-Za-z0-9]{20,}", "GOCS" + r"PX-[A-Za-z0-9_-]{10,}", "AI" + r"za[0-9A-Za-z_-]{30,}", "h" + r"f_[A-Za-z0-9]{30,}", "s" + r"k-[A-Za-z0-9]{20,}"):
            self.assertIsNone(re.search(pat, text), pat)

    def test_prerequisites_md_in_sync(self):
        r = subprocess.run([sys.executable, "scripts/setup/render_prereqs.py", "--check"], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FetchModels(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("fetch_models", REPO / "scripts/setup/fetch_models.py")
        self.fm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fm)
        self.tmp = tempfile.TemporaryDirectory(dir=REPO)
        self.root = Path(self.tmp.name)
        self.payload = b"weights-bytes" * 100
        self.lock = self.root / "lock.json"
        self.write_lock(hashlib.sha256(self.payload).hexdigest())
        self.calls = 0

    def tearDown(self):
        self.tmp.cleanup()

    def write_lock(self, sha):
        self.lock.write_text(json.dumps({"models": [{"id": "m1", "kind": "url", "licence": "MIT", "profiles": ["minimal"], "target_dir": str(self.root / "models"),
                                                     "files": [{"path": "w.bin", "url": "https://example.invalid/w.bin", "sha256": sha, "size": len(self.payload)}]}],
                                         "binaries": [], "fonts": []}))

    def opener(self, req):
        self.calls += 1
        return _Resp(self.payload)

    def run_fm(self, *args):
        logs = []
        rc = self.fm.main(["--lock", str(self.lock), *args], opener=self.opener, log=logs.append)
        return rc, "\n".join(logs)

    def test_download_verify_and_idempotent(self):
        rc, out = self.run_fm("--profile", "minimal")
        self.assertEqual(rc, 0, out)
        self.assertEqual((self.root / "models/w.bin").read_bytes(), self.payload)
        rc, out = self.run_fm("--profile", "minimal")
        self.assertEqual((rc, self.calls), (0, 1), out)
        self.assertIn("already verified", out)

    def test_sha_mismatch_fails_and_retries_once(self):
        self.write_lock("0" * 64)
        rc, out = self.run_fm("--only", "m1")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.calls, 2)
        self.assertIn("mismatch", out)

    def test_dry_run_and_verify_only_write_nothing(self):
        rc, out = self.run_fm("--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("PLAN m1", out)
        rc, out = self.run_fm("--verify-only")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.calls, 0)
        self.assertFalse((self.root / "models/w.bin").exists())

    def test_unknown_only_id(self):
        rc, out = self.run_fm("--only", "nope")
        self.assertEqual(rc, 2, out)

    def test_profile_selection(self):
        sel = {e["id"] for _, e in _lock.selected(LOCK, "minimal")}
        self.assertIn("faster-whisper-medium", sel)
        self.assertNotIn("faster-whisper-large-v3", sel)
        self.assertIn("faster-whisper-large-v3", {e["id"] for _, e in _lock.selected(LOCK, "gpu")})

    def test_expand_defaults(self):
        p = _lock.expand("$" + "{VP_MODELS_DIR}/x", env={"HOME": "/h/u"})
        self.assertTrue(str(p).endswith("video-producer/models/x"))
        self.assertEqual(_lock.expand("$" + "{VP_MODELS_DIR}/x", env={"VP_MODELS_DIR": "/m"}), Path("/m/x"))


class Doctor(unittest.TestCase):
    def setUp(self):
        import doctor
        self.d = doctor

    def test_light_runs_and_reports(self):
        r = subprocess.run([sys.executable, "scripts/setup/doctor.py", "--light", "--json"], cwd=REPO, capture_output=True, text=True)
        rows = json.loads(r.stdout[: r.stdout.rindex("]") + 1])
        self.assertTrue(any(x["check"] == "lock-integrity" and x["status"] == "PASS" for x in rows))
        for x in rows:
            self.assertIn(x["status"], ("PASS", "FAIL", "WARN", "TODO", "SKIP"))
            if x["status"] == "FAIL":
                self.assertTrue(x["fix"], x)

    def test_font_families_brand_kit_schema(self):
        kit = {"fonts": {"latin": "Brand Latin", "arabic": {"family": "Brand Arabic", "licence": "OFL-1.1", "url": "https://x/y.ttf"},
                         "mono": ["Brand Mono", "monospace"], "display": "'A', 'B', sans-serif", "_note": "ignored", "ui": "<Placeholder>"}}
        self.assertEqual(sorted(self.d.font_families(kit)), ["A", "B", "Brand Arabic", "Brand Latin", "Brand Mono"])

    def test_undeclared_brand_font_fails(self):
        with tempfile.TemporaryDirectory(dir=REPO) as t:
            kit = Path(t) / "brand-kit.json"
            kit.write_text(json.dumps({"fonts": {"latin": "Totally Undeclared Font"}}))
            orig = self.d.brand_kit_files
            self.d.brand_kit_files = lambda: [kit]
            try:
                self.d.ROWS.clear()
                self.d.check_fonts(LOCK, light=True)
            finally:
                self.d.brand_kit_files = orig
        bad = [r for r in self.d.ROWS if r["check"] == "font:Totally Undeclared Font"]
        self.assertEqual(bad[0]["status"], "FAIL")
        self.assertIn("models.lock.json", bad[0]["detail"])

    def test_missing_binary_row_has_fix(self):
        deps = {"items": [{"layer": "system", "id": "zz-tool", "binaries": ["zz-not-a-real-binary"], "profiles": ["minimal"], "required": True, "install": {"apt": "zz-tool"}}]}
        self.d.ROWS.clear()
        self.d.check_binaries(deps, "minimal", light=False)
        self.assertEqual(self.d.ROWS[0]["status"], "FAIL")
        self.assertIn("zz-tool", self.d.ROWS[0]["fix"])


class Bootstrap(unittest.TestCase):
    def test_dry_run_changes_nothing(self):
        before = (REPO / ".venv").exists()
        r = subprocess.run(["bash", "scripts/setup/bootstrap.sh", "--dry-run", "--profile", "all", "--skip-models"], cwd=REPO, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dry_run=1", r.stdout)
        self.assertNotIn("! needs sudo, NOT run", r.stdout)
        self.assertEqual((REPO / ".venv").exists(), before)

    def test_bad_profile(self):
        r = subprocess.run(["bash", "scripts/setup/bootstrap.sh", "--profile", "huge", "--dry-run"], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
