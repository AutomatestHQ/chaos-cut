#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
retro Formula v9.0 — Private-GitHub-First Google Drive Episode I/O & Package Cleaner
Google Drive stays 100% clean (raw Doc + raw MP4 in; final MP4 + qa_contact_sheet.png + publish_metadata.json out;
ZERO .zip or .superseded uploads on Drive). Skills, shared tools, and episode asset packs live in the private
the upstream repository Git repository while OAuth credentials remain strictly local in ~/.config/retro/.
Optional quarantine Drive IDs may be supplied via comma-separated CHAOSCUT_QUARANTINE_DRIVE_IDS (validated via parse_drive_id).
"""
from __future__ import annotations

import argparse
import http.server
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

API_BASE_DEFAULT = "https://www.googleapis.com"
OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
CHUNK_SIZE = 16 * 1024 * 1024
REPO_ROOT = Path(__file__).resolve().parents[2]

KNOWN_QUARANTINE_IDS: tuple[str, ...] = tuple(
    part.strip()
    for part in os.environ.get("CHAOSCUT_QUARANTINE_DRIVE_IDS", "").split(",")
    if part.strip()
)


def find_local_client_secret(explicit_path: str = "") -> Path | None:
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path).expanduser())
    candidates.extend([
        Path.home() / ".config/retro/client_secret.json",
        Path.home() / ".config/gws/client_secret.json",
    ])
    candidates.extend(sorted((Path.home() / "Downloads").glob("client_secret*.json")))
    for c in candidates:
        if c.is_file():
            return c
    return None


def parse_drive_id(url_or_id: str) -> str:
    s = url_or_id.strip()
    for pat in (r"/folders/([a-zA-Z0-9_-]{10,})", r"/d/([a-zA-Z0-9_-]{10,})", r"[?&]id=([a-zA-Z0-9_-]{10,})"):
        m = re.search(pat, s)
        if m:
            return m.group(1)
    if re.fullmatch(r"[a-zA-Z0-9_-]{10,}", s):
        return s
    raise ValueError(f"Could not extract Google Drive ID from: {url_or_id}")


def build_trash_request_spec(file_id: str, api_base: str = API_BASE_DEFAULT) -> dict[str, object]:
    fid = parse_drive_id(file_id)
    return {
        "method": "PATCH",
        "url": f"{api_base.rstrip('/')}/drive/v3/files/{fid}?supportsAllDrives=true",
        "body": {"trashed": True},
    }


def is_legacy_drive_package_name(name: str) -> bool:
    low = name.strip().lower()
    return (
        low == "_trash_me_superseded_packages"
        or low.startswith("omg_portable_skill_package")
        or low.endswith(".superseded")
        or ("_all_in_one_" in low and low.endswith(".zip"))
    )


class DriveClient:
    def __init__(self, access_token: str, api_base: str = API_BASE_DEFAULT):
        self.access_token = access_token
        self.api_base = api_base.rstrip("/")

    def _json_req(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {self.access_token}"}
        if data is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(f"{self.api_base}{path}", data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}

    def list_children(self, folder_id: str) -> list[dict]:
        items: list[dict] = []
        page_token = ""
        while True:
            q = urllib.parse.quote(f"'{folder_id}' in parents and trashed = false")
            tok_q = f"&pageToken={urllib.parse.quote(page_token)}" if page_token else ""
            res = self._json_req(
                "GET",
                f"/drive/v3/files?q={q}&pageSize=100&fields=nextPageToken,files(id,name,mimeType,size,modifiedTime)&supportsAllDrives=true&includeItemsFromAllDrives=true{tok_q}",
            )
            items.extend(res.get("files", []))
            page_token = res.get("nextPageToken", "")
            if not page_token:
                break
        return items

    def get_meta(self, file_id: str) -> dict:
        return self._json_req("GET", f"/drive/v3/files/{file_id}?fields=id,name,mimeType,trashed&supportsAllDrives=true")

    def trash_file(self, file_id: str) -> dict[str, object]:
        spec = build_trash_request_spec(file_id, self.api_base)
        try:
            res = self._json_req(str(spec["method"]), f"/drive/v3/files/{parse_drive_id(file_id)}?supportsAllDrives=true", dict(spec["body"]))
            return {"id": file_id, "trashed": True, "name": res.get("name", "")}
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return {"id": file_id, "trashed": False, "skipped": "not_found"}
            raise

    def download_binary(self, file_id: str, dst: Path) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(
            f"{self.api_base}/drive/v3/files/{file_id}?alt=media&supportsAllDrives=true",
            headers={"Authorization": f"Bearer {self.access_token}"},
        )
        with urllib.request.urlopen(req, timeout=300) as resp, dst.open("wb") as out:
            while True:
                chunk = resp.read(4 * 1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
        return dst

    def export_doc_text(self, file_id: str, dst: Path) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(
            f"{self.api_base}/drive/v3/files/{file_id}/export?mimeType=text/plain",
            headers={"Authorization": f"Bearer {self.access_token}"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            dst.write_bytes(resp.read())
        return dst

    def upload_resumable(self, folder_id: str, local_path: Path, *, dedupe_existing: bool = False) -> dict:
        mime = mimetypes.guess_type(local_path.name)[0] or "application/octet-stream"
        existing = _dedupe_file_entries(self.list_children(folder_id), local_path.name)
        if len(existing) > 1 and not dedupe_existing:
            raise ValueError(
                f"Duplicate Drive entries ({len(existing)}) for {local_path.name!r} in folder {folder_id}"
            )
        size = local_path.stat().st_size
        target_id = ""
        if existing:
            target_id = str(existing[0].get("id") or "").strip()
            if not target_id:
                raise ValueError(f"Drive entry for {local_path.name!r} in folder {folder_id} is missing a file id")
            init_url = f"{self.api_base}/upload/drive/v3/files/{target_id}?uploadType=resumable&supportsAllDrives=true"
            init_method = "PATCH"
            meta_bytes = json.dumps({"name": local_path.name}).encode("utf-8")
        else:
            init_url = f"{self.api_base}/upload/drive/v3/files?uploadType=resumable&supportsAllDrives=true"
            init_method = "POST"
            meta_bytes = json.dumps({"name": local_path.name, "parents": [folder_id]}).encode("utf-8")
        req = urllib.request.Request(
            init_url,
            data=meta_bytes,
            method=init_method,
            headers={
                "Authorization": f"Bearer {self.access_token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": mime,
                "X-Upload-Content-Length": str(size),
            },
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            session_uri = resp.headers["Location"]

        result: dict | None = None
        with local_path.open("rb") as fh:
            offset = 0
            while offset < size:
                chunk = fh.read(CHUNK_SIZE)
                end = offset + len(chunk) - 1
                put_req = urllib.request.Request(
                    session_uri,
                    data=chunk,
                    method="PUT",
                    headers={
                        "Content-Length": str(len(chunk)),
                        "Content-Range": f"bytes {offset}-{end}/{size}",
                    },
                )
                try:
                    with urllib.request.urlopen(put_req, timeout=300) as put_resp:
                        result = json.loads(put_resp.read().decode("utf-8"))
                        break
                except urllib.error.HTTPError as exc:
                    if exc.code != 308:
                        raise
                offset += len(chunk)
        upload_confirmed = result is not None
        if result is None:
            result = {"name": local_path.name}
        if dedupe_existing and len(existing) > 1 and upload_confirmed:
            for dup in existing[1:]:
                dup_id = str(dup.get("id") or "")
                if dup_id and dup_id != target_id:
                    self.trash_file(dup_id)
        return result

    def prefix_folder_name(self, folder_id: str, prefix: str = "(Done) ") -> dict:
        meta = self.get_meta(folder_id)
        cur = meta.get("name", "")
        if cur.startswith(prefix) or cur.lstrip().lower().startswith(prefix.strip().lower()):
            return {"id": folder_id, "name": cur, "changed": False}
        new_name = f"{prefix}{cur}"
        updated = self._json_req("PATCH", f"/drive/v3/files/{folder_id}?supportsAllDrives=true", {"name": new_name})
        return {"id": folder_id, "name": updated.get("name", new_name), "changed": True}


def interactive_oauth_login(client_secret_path: Path, token_file: Path) -> str:
    raw = json.loads(client_secret_path.read_text(encoding="utf-8"))
    cfg = raw.get("installed") or raw.get("web") or raw
    client_id = cfg["client_id"]
    client_secret = cfg["client_secret"]
    project_id = cfg.get("project_id", "")

    code_box: dict[str, str] = {}
    error_box: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/favicon.ico":
                self.send_response(204); self.end_headers(); return
            qs = urllib.parse.parse_qs(parsed.query)
            if "error" in qs:
                error_box["error"] = qs["error"][0]
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<h2>Google Drive OAuth was denied or failed. You may close this tab.</h2>")
            elif "code" in qs:
                code_box["code"] = qs["code"][0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<h2>Google Drive OAuth succeeded. You may close this tab.</h2>")
            else:
                self.send_response(400); self.end_headers()

        def log_message(self, *args):
            return

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    srv.timeout = 120
    port = srv.server_port
    redirect_uri = f"http://127.0.0.1:{port}/"
    auth_url = f"{OAUTH_AUTH_URL}?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": DRIVE_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
    })
    if project_id:
        print(f"[preflight] OAuth Test Users: https://console.cloud.google.com/auth/audience?project={project_id}", file=sys.stderr)
        print(f"[preflight] Drive API Enable: https://console.cloud.google.com/apis/library/drive.googleapis.com?project={project_id}", file=sys.stderr)
    print(f"Opening browser for one-time Google Drive authorization:\n{auth_url}", file=sys.stderr)
    webbrowser.open(auth_url)
    deadline = time.monotonic() + 120.0
    try:
        while "code" not in code_box and "error" not in error_box:
            if time.monotonic() > deadline:
                raise TimeoutError("Timed out after 120s waiting for Google Drive OAuth callback.")
            srv.handle_request()
    finally:
        srv.server_close()
    if "error" in error_box:
        raise RuntimeError(f"Google Drive OAuth authorization failed: {error_box['error']}")

    form = urllib.parse.urlencode({
        "code": code_box["code"],
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode("utf-8")
    req = urllib.request.Request(OAUTH_TOKEN_URL, data=form, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        tok_data = json.loads(resp.read().decode("utf-8"))
    tok_data["client_id"] = client_id
    tok_data["client_secret"] = client_secret
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(json.dumps(tok_data, indent=2), encoding="utf-8")
    os.chmod(token_file, 0o600)
    return str(tok_data["access_token"])


class DriveOAuthError(RuntimeError):
    """Structured OAuth error raised when token resolution or refresh fails without leaking secrets."""

    def __init__(self, message: str, *, status_code: int | None = None, detail: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


def _extract_oauth_http_error(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        raw = ""
    if raw:
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict):
                err = str(payload.get("error") or "").strip()
                desc = str(payload.get("error_description") or "").strip()
                parts = [p for p in (err, desc) if p]
                if parts:
                    return ": ".join(parts)
        except (ValueError, TypeError):
            pass
        return raw[:200]
    return str(exc.reason or "HTTP error")


def _normalize_rclone_remote(remote: str) -> str:
    r = str(remote or "").strip()
    if not r or r.startswith("-") or "/" in r or "\\" in r or ".." in r:
        raise ValueError(f"Invalid rclone remote name: {remote!r}")
    core = r[:-1] if r.endswith(":") else r
    if not core or core.startswith("-") or ":" in core:
        raise ValueError(f"Invalid rclone remote name: {remote!r}")
    return f"{core}:"


def _dedupe_file_entries(entries: list[dict], name: str) -> list[dict]:
    """Filter non-folder entries matching exact basename, deduplicate by ID, and sort newest-first."""
    by_id: dict[str, dict] = {}
    no_id: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("name") != name or entry.get("mimeType") == "application/vnd.google-apps.folder":
            continue
        eid = str(entry.get("id") or "")
        if not eid:
            no_id.append(entry)
            continue
        prev = by_id.get(eid)
        if prev is None or str(entry.get("modifiedTime") or "") > str(prev.get("modifiedTime") or ""):
            by_id[eid] = entry
    merged = list(by_id.values()) + no_id
    merged.sort(key=lambda f: (str(f.get("modifiedTime") or ""), str(f.get("id") or "")), reverse=True)
    return merged


def _guard_rclone_operand(value: str, label: str) -> str:
    s = str(value or "").strip()
    if not s or s.startswith("-"):
        raise ValueError(f"Unsafe rclone {label}: {value!r}")
    return s


def rclone_remote_is_ready(remote: str = "gdrive:") -> tuple[bool, str]:
    """Return (True, 'ok') if `rclone` is installed and `remote` is configured & authenticated."""
    try:
        norm = _normalize_rclone_remote(remote)
    except ValueError as exc:
        return False, str(exc)
    if not shutil.which("rclone"):
        return False, "rclone binary not found on PATH"
    try:
        lr = subprocess.run(["rclone", "listremotes"], capture_output=True, text=True, timeout=10, check=False)
    except Exception as exc:
        return False, f"rclone listremotes failed: {exc}"
    if lr.returncode != 0:
        return False, (lr.stderr or lr.stdout or "rclone listremotes failed").strip()[:200]
    configured = {line.strip() for line in lr.stdout.splitlines() if line.strip()}
    if norm not in configured:
        return False, f"rclone remote {norm!r} not configured (configured: {sorted(configured)})"
    try:
        ab = subprocess.run(["rclone", "about", norm, "--json"], capture_output=True, text=True, timeout=15, check=False)
    except Exception as exc:
        return False, f"rclone about {norm} failed: {exc}"
    if ab.returncode != 0:
        msg = (ab.stderr or ab.stdout or f"exit {ab.returncode}").strip().splitlines()[0][:200]
        return False, f"rclone remote {norm} authentication check failed: {msg}"
    return True, "ok"


class RcloneDriveClient:
    """Google Drive client backed by an authenticated local `rclone` remote (e.g. `gdrive:`)."""

    def __init__(self, remote: str = "gdrive:", api_base: str = API_BASE_DEFAULT) -> None:
        self.remote = _normalize_rclone_remote(remote)
        self.api_base = api_base.rstrip("/")
        self._cached_rest_client: DriveClient | None = None

    def _run_rclone(self, args: list[str], *, timeout: int = 300) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(["rclone", *args], capture_output=True, text=True, timeout=timeout, check=False)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]
            raise RuntimeError(f"rclone {' '.join(args[:2])} failed: {err}")
        return proc

    def _rest_client(self) -> DriveClient:
        if self._cached_rest_client is not None:
            return self._cached_rest_client
        # Refresh rclone OAuth token cleanly if expired, then load access_token in-memory for ID-based Drive v3 PATCH/GET.
        self._run_rclone(["about", self.remote, "--json"], timeout=15)
        cfg_proc = self._run_rclone(["config", "dump"], timeout=15)
        cfg = json.loads(cfg_proc.stdout or "{}")
        sec = cfg.get(self.remote.rstrip(":"))
        if not isinstance(sec, dict):
            raise RuntimeError(f"rclone remote {self.remote!r} missing from rclone config dump")
        raw_tok = sec.get("token")
        tok_obj = json.loads(raw_tok) if isinstance(raw_tok, str) else raw_tok
        access_token = str((tok_obj or {}).get("access_token") or "").strip()
        if not access_token:
            raise RuntimeError(
                f"rclone remote {self.remote!r} has no OAuth access_token for ID-based folder metadata/rename; "
                f"re-authenticate with `rclone config reconnect {self.remote}` or `gdrive_episode_lifecycle.py auth`."
            )
        self._cached_rest_client = DriveClient(access_token, api_base=self.api_base)
        return self._cached_rest_client

    def list_children(self, folder_id: str) -> list[dict]:
        fid = parse_drive_id(folder_id)
        proc = self._run_rclone(
            ["lsjson", "--drive-root-folder-id", fid, "--max-depth", "1", self.remote],
            timeout=60,
        )
        raw_items = json.loads(proc.stdout or "[]")
        items: list[dict] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            is_dir = bool(entry.get("IsDir"))
            items.append({
                "id": str(entry.get("ID", "")),
                "name": str(entry.get("Name", "")),
                "mimeType": "application/vnd.google-apps.folder" if is_dir else str(entry.get("MimeType", "")),
                "size": str(entry["Size"]) if entry.get("Size") is not None else "",
                "modifiedTime": str(entry.get("ModTime", "")),
            })
        return items

    def get_meta(self, file_id: str) -> dict:
        return self._rest_client().get_meta(file_id)

    def trash_file(self, file_id: str) -> dict[str, object]:
        return self._rest_client().trash_file(file_id)

    def download_binary(self, file_id: str, dst: Path) -> Path:
        fid = _guard_rclone_operand(parse_drive_id(file_id), "file_id")
        dst_resolved = _guard_rclone_operand(str(Path(dst).resolve()), "destination path")
        dst.parent.mkdir(parents=True, exist_ok=True)
        self._run_rclone(["backend", "copyid", self.remote, fid, dst_resolved], timeout=300)
        return dst

    def export_doc_text(self, file_id: str, dst: Path) -> Path:
        fid = _guard_rclone_operand(parse_drive_id(file_id), "file_id")
        dst.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dst.parent, prefix=".gdoc_export_") as td:
            td_path = Path(td).resolve()
            self._run_rclone(
                ["backend", "copyid", "--drive-export-formats", "txt", self.remote, fid, f"{td_path}/"],
                timeout=120,
            )
            exported = [p for p in td_path.iterdir() if p.is_file()]
            if not exported:
                raise RuntimeError(f"rclone export produced no text file for Google Doc ID {fid}")
            shutil.move(str(exported[0]), str(dst))
        return dst

    def upload_resumable(self, folder_id: str, local_path: Path, *, dedupe_existing: bool = False) -> dict:
        fid = _guard_rclone_operand(parse_drive_id(folder_id), "folder_id")
        src_resolved = _guard_rclone_operand(str(Path(local_path).resolve()), "local upload path")
        remote_name = _guard_rclone_operand(local_path.name, "remote filename")
        existing = _dedupe_file_entries(self.list_children(fid), local_path.name)
        if len(existing) > 1:
            if not dedupe_existing:
                raise ValueError(
                    f"Duplicate Drive entries ({len(existing)}) for {local_path.name!r} in folder {fid}"
                )
            # Name-based `rclone copyto` cannot guarantee which duplicate ID Drive updates;
            # delegate to ID-targeted REST PATCH + post-upload duplicate trashing.
            return self._rest_client().upload_resumable(fid, local_path, dedupe_existing=True)
        self._run_rclone(
            [
                "copyto",
                "--drive-root-folder-id", fid,
                "--no-traverse",
                "--ignore-times",
                src_resolved,
                f"{self.remote}{remote_name}",
            ],
            timeout=600,
        )
        return {"name": local_path.name}

    def _rclone_find_dir_path(self, folder_id: str) -> tuple[str, str] | None:
        """Locate nested Drive folder `(relative_path, name)` by folder ID via `rclone lsjson -R --dirs-only`."""
        fid = parse_drive_id(folder_id)
        proc = self._run_rclone(["lsjson", "-R", "--dirs-only", self.remote], timeout=120)
        entries = json.loads(proc.stdout or "[]")
        for entry in entries:
            if isinstance(entry, dict) and str(entry.get("ID", "")) == fid:
                rel_path = str(entry.get("Path") or entry.get("Name") or "").strip("/")
                name = str(entry.get("Name") or Path(rel_path).name)
                if rel_path:
                    return rel_path, name
        return None

    def prefix_folder_name(self, folder_id: str, prefix: str = "(Done) ") -> dict:
        fid = parse_drive_id(folder_id)
        try:
            return self._rest_client().prefix_folder_name(fid, prefix=prefix)
        except Exception as rest_exc:
            found = self._rclone_find_dir_path(fid)
            if found is None:
                raise RuntimeError(
                    f"Could not locate Drive folder {fid} via REST ({rest_exc}) or rclone lsjson on {self.remote}"
                ) from rest_exc
            rel_path, cur_name = found
            if cur_name.startswith(prefix) or cur_name.lstrip().lower().startswith(prefix.strip().lower()):
                return {"id": fid, "name": cur_name, "path": rel_path, "changed": False, "transport": "rclone"}
            new_name = f"{prefix}{cur_name}"
            parent = rel_path.rsplit("/", 1)[0] if "/" in rel_path else ""
            new_rel_path = f"{parent}/{new_name}" if parent else new_name
            src_op = _guard_rclone_operand(rel_path, "source folder path")
            dst_op = _guard_rclone_operand(new_rel_path, "renamed folder path")
            self._run_rclone(["moveto", f"{self.remote}{src_op}", f"{self.remote}{dst_op}"], timeout=60)
            return {"id": fid, "name": new_name, "path": new_rel_path, "changed": True, "transport": "rclone"}


def resolve_access_token(token_file: Path, auto_auth: bool = True) -> str:
    if token_file.is_file():
        try:
            saved = json.loads(token_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DriveOAuthError(f"Invalid OAuth token JSON at {token_file}: {exc}") from exc
        if saved.get("refresh_token") and saved.get("client_id") and saved.get("client_secret"):
            form = urllib.parse.urlencode({
                "client_id": saved["client_id"],
                "client_secret": saved["client_secret"],
                "refresh_token": saved["refresh_token"],
                "grant_type": "refresh_token",
            }).encode("utf-8")
            req = urllib.request.Request(OAUTH_TOKEN_URL, data=form, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    refreshed = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = _extract_oauth_http_error(exc)
                raise DriveOAuthError(
                    f"OAuth token refresh returned HTTP {exc.code} ({detail}) for {token_file}",
                    status_code=exc.code,
                    detail=detail,
                ) from exc
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                raise DriveOAuthError(f"OAuth token refresh failed for {token_file}: {exc}") from exc
            if "access_token" not in refreshed:
                raise DriveOAuthError(f"OAuth token refresh response missing access_token for {token_file}")
            saved["access_token"] = refreshed["access_token"]
            token_file.write_text(json.dumps(saved, indent=2), encoding="utf-8")
            os.chmod(token_file, 0o600)
            return str(refreshed["access_token"])
        if saved.get("access_token"):
            return str(saved["access_token"])
    if auto_auth:
        sec = find_local_client_secret()
        if sec is None:
            raise DriveOAuthError("Place Desktop OAuth JSON at ~/.config/retro/client_secret.json first.")
        return interactive_oauth_login(sec, token_file)
    raise DriveOAuthError(f"No OAuth token at {token_file}")


def resolve_drive_client(
    token_file: Path,
    *,
    auto_auth: bool = True,
    transport: str = "auto",
    rclone_remote: str = "gdrive:",
) -> DriveClient | RcloneDriveClient:
    """Resolve DriveClient (OAuth) or RcloneDriveClient with automatic rclone fallback & clear diagnostics."""
    norm_remote = _normalize_rclone_remote(rclone_remote)
    if transport == "rclone":
        ready, reason = rclone_remote_is_ready(norm_remote)
        if not ready:
            raise SystemExit(
                f"ERROR: rclone transport requested but remote {norm_remote!r} is not ready ({reason}). "
                f"Run `rclone config reconnect {norm_remote}` or pass `--transport oauth`."
            )
        return RcloneDriveClient(remote=norm_remote)

    try:
        token = resolve_access_token(token_file, auto_auth=auto_auth)
        return DriveClient(token)
    except DriveOAuthError as oauth_err:
        if transport == "auto":
            ready, rclone_reason = rclone_remote_is_ready(norm_remote)
            if ready:
                print(
                    f"[drive] OAuth failed ({oauth_err}); falling back to authenticated rclone remote {norm_remote}",
                    file=sys.stderr,
                )
                return RcloneDriveClient(remote=norm_remote)
            raise SystemExit(
                f"ERROR: Google Drive OAuth failed ({oauth_err}) and rclone fallback {norm_remote!r} is unavailable ({rclone_reason}).\n"
                f"Fix with either:\n"
                f"  1. Re-authenticate OAuth: python3 shared/scripts/gdrive_episode_lifecycle.py auth\n"
                f"  2. Configure/reconnect rclone: rclone config reconnect {norm_remote}"
            ) from oauth_err
        ready, _ = rclone_remote_is_ready(norm_remote)
        hint = f" (or re-run with `--transport rclone` using {norm_remote})" if ready else ""
        raise SystemExit(
            f"ERROR: Google Drive OAuth failed ({oauth_err}). Re-run `python3 shared/scripts/gdrive_episode_lifecycle.py auth`{hint}."
        ) from oauth_err


def purge_drive_skill_packages(
    client: DriveClient,
    omg_root_id: str = "EXAMPLE_DRIVE_FOLDER_ID_000000000",
    dry_run: bool = False,
) -> dict[str, object]:
    trashed: list[dict[str, object]] = []
    seen: set[str] = set()
    validated_quarantine = [parse_drive_id(qid) for qid in KNOWN_QUARANTINE_IDS]
    for known_id in validated_quarantine:
        seen.add(known_id)
        trashed.append({"id": known_id, "dryRun": True, "wouldTrash": True} if dry_run else client.trash_file(known_id))
    if omg_root_id:
        for item in client.list_children(parse_drive_id(omg_root_id)):
            fid = item["id"]
            if fid not in seen and is_legacy_drive_package_name(item.get("name", "")):
                seen.add(fid)
                trashed.append({"id": fid, "name": item.get("name", ""), "dryRun": True, "wouldTrash": True} if dry_run else client.trash_file(fid))
            elif item.get("mimeType") == "application/vnd.google-apps.folder" and not is_legacy_drive_package_name(item.get("name", "")):
                for sub in client.list_children(fid):
                    sfid = sub["id"]
                    if sfid not in seen and is_legacy_drive_package_name(sub.get("name", "")):
                        seen.add(sfid)
                        trashed.append({"id": sfid, "name": sub.get("name", ""), "dryRun": True, "wouldTrash": True} if dry_run else client.trash_file(sfid))
    if dry_run:
        return {"dryRun": True, "wouldTrashCount": len(trashed), "items": trashed}
    return {"dryRun": False, "trashedCount": sum(1 for x in trashed if x.get("trashed")), "items": trashed}


def overlay_git_episode_workspace(workdir: Path, repo_root: Path, episode_slug: str = "") -> dict[str, str]:
    workdir.mkdir(parents=True, exist_ok=True)
    import worktree_symlink_guard
    worktree_symlink_guard.repair_shared_symlinks(workdir, repo_root)
    shared_src = repo_root / "shared"
    if shared_src.is_dir():
        shutil.copytree(shared_src, workdir / "shared", dirs_exist_ok=True)
    if str(Path(__file__).resolve().parent) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    import brand_overlay_paths
    omg_skill_src = brand_overlay_paths.legacy_path("skills/omg-shorts", repo_root)
    if omg_skill_src.is_dir():
        shutil.copy2(omg_skill_src / "SKILL.md", workdir / "SKILL.md")
        if (omg_skill_src / "references").is_dir():
            shutil.copytree(omg_skill_src / "references", workdir / "references", dirs_exist_ok=True)
    ep_path = ""
    if episode_slug:
        cand = brand_overlay_paths.episode_pack_dir(episode_slug, repo_root)
        if not cand.is_dir():
            raise FileNotFoundError(f"Episode pack not found in git repo: {cand}")
        shutil.copytree(cand, workdir / "episode", dirs_exist_ok=True)
        ep_path = str(cand)
    return {"workdir": str(workdir), "repoRoot": str(repo_root), "episodePack": ep_path}


RAW_VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv")
RAW_AUDIO_SUFFIXES = (".wav", ".flac", ".m4a", ".mp3")
EXECUTABLE_SUFFIXES = (".py", ".sh", ".bash", ".exe")
EXECUTABLE_MIME_TYPES = (
    "application/x-executable",
    "application/x-elf",
    "application/x-mach-binary",
    "application/x-dosexec",
    "application/x-msdownload",
    "application/x-sh",
    "application/x-shellscript",
    "text/x-sh",
    "text/x-shellscript",
    "text/x-python",
    "application/x-python-code",
)
PACK_ASSET_SUFFIXES = (
    ".json", ".yaml", ".yml", ".md", ".svg", ".tsx",
    ".wav", ".flac", ".m4a", ".mp3", ".png", ".mp4", ".mov", ".mkv", ".pptx",
)
SCRIPT_ASSET_SUFFIXES = (".py", ".sh", ".bash", ".exe")
DRAFT_PUSH_SUFFIXES = (".mp4", ".png", ".json", ".srt", ".md", ".txt", ".zip", ".log", ".jsonl")
COMPLETE_UPLOAD_SUFFIXES = (".mp4", ".png", ".json", ".srt", ".md", ".txt", ".log", ".jsonl")
TELEMETRY_ARTIFACT_SUFFIXES = (
    ".debug_report.json",
    ".debug_report.md",
    ".telemetry.json",
    ".qa.txt",
    ".log",
    ".jsonl",
    ".trace.json",
    ".trace.log",
)


NON_SCRIPT_AGENT_DOC_STEMS = {
    "agents",
    "prompt",
    "workstation_implementation_prompt",
    "implementation_prompt",
    "claude",
    "gemini",
    "readme",
    "changelog",
    "provenance",
    "licences",
    "licenses",
}


def is_non_script_agent_or_prompt_doc(name: str) -> bool:
    """Return True for agent/prompt/telemetry markdown or Google Docs that must never clobber inputs/script.txt."""
    low = name.strip().lower()
    if is_telemetry_or_qa_artifact_name(low) or ".debug_report" in low:
        return True
    stem = low[:-3] if low.endswith(".md") else (low[:-4] if low.endswith(".txt") else low)
    return stem in NON_SCRIPT_AGENT_DOC_STEMS or stem.endswith("_prompt")


def is_telemetry_or_qa_artifact_name(name: str) -> bool:
    low = name.strip().lower()
    return low.endswith(TELEMETRY_ARTIFACT_SUFFIXES) or low.startswith("qa_contact_sheet")


def _collect_upload_candidates(workdir: Path, suffixes: tuple[str, ...]) -> list[Path]:
    """Collect deliverables in output/ and debug trace logs in output/ + logs/ (never raw_*)."""
    workdir_root = workdir.resolve()
    out_dir = workdir / "output"
    logs_dir = workdir / "logs"
    candidates: list[Path] = []
    seen_names: set[str] = set()
    if out_dir.is_dir():
        for f in sorted(out_dir.glob("*")):
            if (
                f.is_file()
                and not f.name.startswith("raw_")
                and (f.suffix.lower() in suffixes or is_telemetry_or_qa_artifact_name(f.name))
            ):
                resolved = _assert_inside_dir(f, workdir_root)
                if f.name not in seen_names:
                    seen_names.add(f.name)
                    candidates.append(resolved)
    if logs_dir.is_dir():
        for f in sorted(logs_dir.rglob("*")):
            if f.is_file() and not f.name.startswith("raw_") and is_telemetry_or_qa_artifact_name(f.name):
                resolved = _assert_inside_dir(f, workdir_root)
                if f.name not in seen_names:
                    seen_names.add(f.name)
                    candidates.append(resolved)
    return candidates


# Default ext4 home workdir root for pulled episodes (never the system temp dir);
# pass --workdir under <large-data-root> for large episode media/renders.
DEFAULT_WORKDIR_ROOT = Path.home() / "ai" / "retro-episodes"


def validate_drive_name(name: object) -> str | None:
    """Return a rejection reason if a Drive item name is unsafe, or None if valid."""
    if not isinstance(name, str) or not name or not name.strip():
        return "empty Drive name"
    if "\x00" in name:
        return "Drive name contains NUL byte"
    if "/" in name or "\\" in name:
        return "Drive name contains path separator"
    if name in (".", ".."):
        return "Drive name is a parent or current directory token"
    if os.path.isabs(name) or Path(name).is_absolute() or re.match(r"^[A-Za-z]:", name):
        return "Drive name is an absolute path"
    return None


def _assert_inside_dir(candidate: Path, root: Path) -> Path:
    """Resolve candidate and ensure it stays strictly inside root."""
    root_resolved = root.resolve()
    cand_resolved = candidate.resolve()
    if cand_resolved == root_resolved or not cand_resolved.is_relative_to(root_resolved):
        raise ValueError(f"Resolved path escapes allowed directory {root_resolved}: {candidate}")
    return cand_resolved


def _item_has_exec_metadata(item: dict) -> bool:
    if item.get("executable") is True:
        return True
    for key in ("mode", "unixMode"):
        raw = item.get(key)
        if raw is None:
            continue
        try:
            mode_val = int(raw, 8) if isinstance(raw, str) else int(raw)
        except (TypeError, ValueError):
            continue
        if mode_val & 0o111:
            return True
    app_props = item.get("appProperties")
    if isinstance(app_props, dict):
        if str(app_props.get("executable", "")).lower() in ("1", "true", "yes"):
            return True
        raw_mode = app_props.get("mode") or app_props.get("unixMode")
        if raw_mode is not None:
            try:
                mode_val = int(str(raw_mode), 8) if isinstance(raw_mode, str) else int(raw_mode)
                if mode_val & 0o111:
                    return True
            except (TypeError, ValueError):
                pass
    return False


def _executable_rejection_reason(name: str, mime: str, item: dict, dst: Path | None = None) -> str | None:
    suffix = Path(name).suffix.lower()
    if suffix in EXECUTABLE_SUFFIXES:
        return f"executable file type '{suffix}' refused without --allow-scripts"
    if mime.lower() in EXECUTABLE_MIME_TYPES:
        return f"executable mime type '{mime}' refused without --allow-scripts"
    if suffix == "":
        if _item_has_exec_metadata(item):
            return "extensionless executable refused without --allow-scripts"
        if dst is not None and dst.is_file() and (dst.stat().st_mode & 0o111):
            return "extensionless file with executable bit refused without --allow-scripts"
    return None


def _is_raw_media_item(name: str, mime: str) -> bool:
    low = name.lower()
    return (
        mime.startswith("video/")
        or mime.startswith("audio/")
        or low.endswith(RAW_VIDEO_SUFFIXES)
        or low.endswith(RAW_AUDIO_SUFFIXES)
    )


def _pull_folder_items(
    client: DriveClient,
    folder_id: str,
    target_dir: Path,
    *,
    inputs_root: Path,
    recursive: bool,
    allow_scripts: bool,
    dry_run: bool,
    out_paths: list[str],
    rejected: list[dict[str, str]],
) -> None:
    if not dry_run:
        target_dir.mkdir(parents=True, exist_ok=True)
    for item in client.list_children(folder_id):
        item_id = str(item.get("id", ""))
        name = item.get("name", "")
        mime = str(item.get("mimeType", ""))
        bad_reason = validate_drive_name(name)
        if bad_reason is not None:
            rejected.append({"id": item_id, "name": str(name), "reason": bad_reason})
            print(f"REJECTED Drive item {name!r}: {bad_reason}", file=sys.stderr)
            continue
        if is_legacy_drive_package_name(name) or name.startswith("retro - ") or name in ("qa_contact_sheet.png", "publish_metadata.json") or is_telemetry_or_qa_artifact_name(name):
            continue
        if mime == "application/vnd.google-apps.folder":
            if recursive:
                sub_dir = target_dir / name
                try:
                    _assert_inside_dir(sub_dir, inputs_root)
                except ValueError as exc:
                    rejected.append({"id": item_id, "name": name, "reason": str(exc)})
                    print(f"REJECTED Drive folder {name!r}: {exc}", file=sys.stderr)
                    continue
                _pull_folder_items(
                    client,
                    item["id"],
                    sub_dir,
                    inputs_root=inputs_root,
                    recursive=True,
                    allow_scripts=allow_scripts,
                    dry_run=dry_run,
                    out_paths=out_paths,
                    rejected=rejected,
                )
            continue
        if is_non_script_agent_or_prompt_doc(name) and target_dir.resolve() == inputs_root.resolve():
            continue
        if mime == "application/vnd.google-apps.document":
            if is_non_script_agent_or_prompt_doc(name):
                continue
            is_root = target_dir.resolve() == inputs_root.resolve()
            dst = target_dir / ("script.txt" if is_root else f"{name}.txt")
            try:
                _assert_inside_dir(dst, inputs_root)
            except ValueError as exc:
                rejected.append({"id": item_id, "name": name, "reason": str(exc)})
                print(f"REJECTED Drive doc {name!r}: {exc}", file=sys.stderr)
                continue
            if not dry_run:
                client.export_doc_text(item["id"], dst)
            out_paths.append(str(dst))
            continue

        dst = target_dir / name
        if recursive and not allow_scripts:
            exec_reason = _executable_rejection_reason(name, mime, item, dst=dst)
            if exec_reason is not None:
                rejected.append({"id": item_id, "name": name, "reason": exec_reason})
                print(f"REJECTED Drive item {name!r}: {exec_reason}", file=sys.stderr)
                continue

        suffix = Path(name).suffix.lower()
        allowed_recursive_suffixes = PACK_ASSET_SUFFIXES + (SCRIPT_ASSET_SUFFIXES if allow_scripts else ())
        if not (_is_raw_media_item(name, mime) or (recursive and suffix in allowed_recursive_suffixes)):
            continue

        if not allow_scripts:
            exec_reason = _executable_rejection_reason(name, mime, item, dst=dst)
            if exec_reason is not None:
                rejected.append({"id": item_id, "name": name, "reason": exec_reason})
                print(f"REJECTED Drive item {name!r}: {exec_reason}", file=sys.stderr)
                continue

        try:
            _assert_inside_dir(dst, inputs_root)
        except ValueError as exc:
            rejected.append({"id": item_id, "name": name, "reason": str(exc)})
            print(f"REJECTED Drive item {name!r}: {exc}", file=sys.stderr)
            continue

        if not dry_run and not dst.is_file():
            client.download_binary(item["id"], dst)
            if not allow_scripts and suffix == "" and dst.is_file() and (dst.stat().st_mode & 0o111):
                dst.unlink(missing_ok=True)
                reason = "extensionless file with executable bit refused without --allow-scripts"
                rejected.append({"id": item_id, "name": name, "reason": reason})
                print(f"REJECTED Drive item {name!r}: {reason}", file=sys.stderr)
                continue
        out_paths.append(str(dst))


def pull_raw_episode_from_drive(
    client: DriveClient,
    folder_id: str,
    workdir: Path,
    repo_root: Path = REPO_ROOT,
    episode_slug: str = "",
    purge_packages: bool = False,
    omg_root_id: str = "EXAMPLE_DRIVE_FOLDER_ID_000000000",
    dry_run: bool = False,
    recursive: bool = False,
    allow_scripts: bool = False,
) -> dict[str, object]:
    inputs_dir = workdir / "inputs"
    inputs_root = inputs_dir.resolve()
    rejected: list[dict[str, str]] = []
    if dry_run:
        planned_downloads: list[str] = []
        _pull_folder_items(
            client,
            folder_id,
            inputs_dir,
            inputs_root=inputs_root,
            recursive=recursive,
            allow_scripts=allow_scripts,
            dry_run=True,
            out_paths=planned_downloads,
            rejected=rejected,
        )
        purge_res = purge_drive_skill_packages(client, omg_root_id=omg_root_id, dry_run=True) if purge_packages else {"skipped": True}
        return {
            "dryRun": True,
            "workdir": str(workdir),
            "wouldDownload": planned_downloads,
            "rejected": rejected,
            "purgedDrivePackages": purge_res,
        }

    overlay = overlay_git_episode_workspace(workdir, repo_root, episode_slug=episode_slug)
    downloaded: list[str] = []
    _pull_folder_items(
        client,
        folder_id,
        inputs_dir,
        inputs_root=inputs_root,
        recursive=recursive,
        allow_scripts=allow_scripts,
        dry_run=False,
        out_paths=downloaded,
        rejected=rejected,
    )
    purge_res = purge_drive_skill_packages(client, omg_root_id=omg_root_id, dry_run=False) if purge_packages else {"skipped": True}
    return {
        **overlay,
        "dryRun": False,
        "downloadedRawInputs": downloaded,
        "rejected": rejected,
        "purgedDrivePackages": purge_res,
    }


def push_draft_episode_workspace(
    client: DriveClient,
    folder_id: str,
    workdir: Path,
    *,
    files: list[str] | None = None,
    overwrite_telemetry: bool = False,
    dry_run: bool = False,
) -> dict[str, object]:
    """Upload draft deliverables without renaming the Drive folder to (Done) and without purging source files."""
    workdir_root = workdir.resolve()
    out_dir = workdir / "output"
    if files:
        candidates: list[Path] = []
        for f in files:
            raw = Path(f)
            if raw.is_absolute():
                cand = raw
            else:
                cwd_cand = raw.resolve()
                cand = cwd_cand if (cwd_cand != workdir_root and cwd_cand.is_relative_to(workdir_root)) else (workdir / raw)
            resolved = _assert_inside_dir(cand, workdir_root)
            if not resolved.is_file():
                raise FileNotFoundError(f"Draft upload file not found: {f}")
            candidates.append(resolved)
    else:
        candidates = _collect_upload_candidates(workdir, DRAFT_PUSH_SUFFIXES)
    for p in candidates:
        if is_legacy_drive_package_name(p.name):
            raise ValueError(f"Banned legacy Drive package filename rejected: {p.name}")

    existing_names = {
        str(item.get("name", ""))
        for item in client.list_children(folder_id)
        if item.get("name")
    }
    to_upload: list[Path] = []
    skipped_existing: list[str] = []
    seen_names = set(existing_names)
    for f in candidates:
        if f.name in seen_names and not (overwrite_telemetry and is_telemetry_or_qa_artifact_name(f.name)):
            skipped_existing.append(f.name)
            print(f"SKIPPED existing Drive file: {f.name}", file=sys.stderr)
            continue
        seen_names.add(f.name)
        to_upload.append(f)

    if dry_run:
        return {
            "dryRun": True,
            "draft": True,
            "folderRenamed": False,
            "wouldUpload": [f.name for f in to_upload],
            "skippedExisting": skipped_existing,
        }
    uploaded = []
    for f in to_upload:
        res = client.upload_resumable(folder_id, f)
        uploaded.append(res.get("name", f.name))
    return {
        "dryRun": False,
        "draft": True,
        "folderRenamed": False,
        "uploaded": uploaded,
        "skippedExisting": skipped_existing,
    }


def complete_episode_workspace(
    client: DriveClient,
    folder_id: str,
    workdir: Path,
    prefix: str = "(Done) ",
    cleanup: bool = False,
    dry_run: bool = False,
) -> dict[str, object]:
    candidates = _collect_upload_candidates(workdir, COMPLETE_UPLOAD_SUFFIXES)
    for p in candidates:
        if is_legacy_drive_package_name(p.name):
            raise ValueError(f"Banned legacy Drive package filename rejected: {p.name}")
    is_in_temp = Path(workdir).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    if dry_run:
        return {
            "dryRun": True,
            "wouldUpload": [f.name for f in candidates],
            "wouldRenameFolder": {"id": folder_id, "prefix": prefix},
            "wouldCleanTemp": bool(cleanup and is_in_temp),
            "cleanupSkipped": bool(cleanup and not is_in_temp),
        }

    uploaded = []
    for f in candidates:
        res = client.upload_resumable(folder_id, f)
        uploaded.append(res.get("name", f.name))
    renamed = client.prefix_folder_name(folder_id, prefix=prefix)
    did_clean = False
    if cleanup and is_in_temp:
        shutil.rmtree(workdir, ignore_errors=True)
        did_clean = True
    return {
        "dryRun": False,
        "uploaded": uploaded,
        "folderRename": renamed,
        "cleanedTemp": did_clean,
        "cleanupSkipped": bool(cleanup and not did_clean),
    }


def _drive_write_command(args: argparse.Namespace) -> str:
    """Name of the real (non dry-run) Drive-writing command being run, or "" when it only reads."""
    if args.dry_run:
        return ""
    if args.cmd in ("push", "complete", "purge-packages"):
        return str(args.cmd)
    if args.cmd == "pull" and args.purge_packages and not args.skip_purge:
        return "pull --purge-packages"
    return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Formula v9.0 Private-Git-First Google Drive Episode I/O")
    ap.add_argument("--token-file", default=str(Path.home() / ".config/retro/gdrive_oauth.json"))
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    ap.add_argument("--no-auto-auth", action="store_true")
    ap.add_argument("--transport", choices=("auto", "oauth", "rclone"), default="auto", help="Drive transport (auto falls back to rclone if OAuth refresh fails)")
    ap.add_argument("--rclone-remote", default="gdrive:", help="rclone remote name used by --transport rclone or auto fallback")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_auth = sub.add_parser("auth")
    p_auth.add_argument("--client-secret", default="")

    p_purge = sub.add_parser("purge-packages")
    p_purge.add_argument("--retro-root", default="EXAMPLE_DRIVE_FOLDER_ID_000000000")
    p_purge.add_argument("--dry-run", action="store_true")
    p_purge.add_argument("--owner-asked", action="store_true", help="Required for a real purge: the owner explicitly asked for it (Drive is read-only by default)")

    p_pull = sub.add_parser("pull")
    p_pull.add_argument("folder")
    p_pull.add_argument("--episode", default="", help="Episode slug under episodes/<slug> in the upstream repository")
    p_pull.add_argument("--workdir", default="")
    p_pull.add_argument("--retro-root", default="EXAMPLE_DRIVE_FOLDER_ID_000000000")
    p_pull.add_argument("--skip-purge", action="store_true", help="Default behavior: keep existing source files untouched")
    p_pull.add_argument("--purge-packages", action="store_true", help="Opt in to purging legacy Drive packages")
    p_pull.add_argument("--recursive", action="store_true", help="Recurse into non-legacy Drive subfolders")
    p_pull.add_argument("--allow-scripts", action="store_true", help="With --recursive, allow executable/script file types")
    p_pull.add_argument("--dry-run", action="store_true")
    p_pull.add_argument("--owner-asked", action="store_true", help="Required with --purge-packages (a real purge trashes Drive files): the owner explicitly asked for it")

    p_push = sub.add_parser("push")
    p_push.add_argument("folder")
    p_push.add_argument("--workdir", required=True)
    p_push.add_argument("--file", dest="files", action="append", default=[])
    p_push.add_argument("--skip-purge", action="store_true", help="Accepted no-op: draft push never purges source files")
    p_push.add_argument("--overwrite-telemetry", action="store_true", help="Update existing *.debug_report.*, *.telemetry.json, *.qa.txt, *.log, *.jsonl, and *.trace.* files on Drive without touching raw media")
    p_push.add_argument("--dry-run", action="store_true")
    p_push.add_argument("--owner-asked", action="store_true", help="Required for a real push: the owner explicitly asked for this upload (Drive is read-only by default)")

    p_comp = sub.add_parser("complete")
    p_comp.add_argument("folder")
    p_comp.add_argument("--workdir", required=True)
    p_comp.add_argument("--prefix", default="(Done) ")
    p_comp.add_argument("--cleanup", action="store_true")
    p_comp.add_argument("--dry-run", action="store_true")
    p_comp.add_argument("--owner-asked", action="store_true", help="Required for a real complete (uploads and renames the Drive folder): the owner explicitly asked for it")

    args = ap.parse_args(argv)
    tok_path = Path(args.token_file).expanduser()
    if args.cmd == "auth":
        sec = find_local_client_secret(args.client_secret)
        if sec is None:
            raise SystemExit("ERROR: No local Desktop OAuth client_secret.json found in ~/.config/retro/")
        interactive_oauth_login(sec, tok_path)
        return 0

    gated = _drive_write_command(args)
    if gated and not args.owner_asked:
        print(f"{gated} writes to the owner's Drive: refused without --owner-asked (use --dry-run to preview)", file=sys.stderr)
        return 2
    client = resolve_drive_client(
        tok_path,
        auto_auth=not args.no_auto_auth,
        transport=args.transport,
        rclone_remote=args.rclone_remote,
    )
    if args.cmd == "purge-packages":
        print(
            json.dumps(
                purge_drive_skill_packages(client, omg_root_id=args.retro_root, dry_run=args.dry_run),
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    if args.cmd == "pull":
        fid = parse_drive_id(args.folder)
        wdir = Path(args.workdir) if args.workdir else DEFAULT_WORKDIR_ROOT / f"retro-ep-{fid}"
        res = pull_raw_episode_from_drive(
            client,
            fid,
            wdir,
            repo_root=args.repo_root,
            episode_slug=args.episode,
            purge_packages=bool(args.purge_packages and not args.skip_purge),
            omg_root_id=args.retro_root,
            dry_run=args.dry_run,
            recursive=bool(args.recursive),
            allow_scripts=bool(args.allow_scripts),
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 1 if res.get("rejected") else 0
    if args.cmd == "push":
        fid = parse_drive_id(args.folder)
        res = push_draft_episode_workspace(
            client,
            fid,
            Path(args.workdir),
            files=list(args.files) or None,
            overwrite_telemetry=bool(args.overwrite_telemetry),
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "complete":
        fid = parse_drive_id(args.folder)
        res = complete_episode_workspace(
            client,
            fid,
            Path(args.workdir),
            prefix=args.prefix,
            cleanup=args.cleanup,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
