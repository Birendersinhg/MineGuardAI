"""Copy every object from the OLD Supabase Storage bucket to a NEW project's bucket.

Keeps the exact same object paths, so the paths already stored in PostgreSQL
(image_ref / source_media_ref) keep working after you switch SUPABASE_URL.

Read-only on the old project (never deletes). Safe to re-run: objects already
present in the new bucket are skipped. Stdlib only.

Keys are read from environment variables, never from arguments or files:

  PowerShell:
    $env:OLD_SUPABASE_URL="https://OLDREF.supabase.co"
    $env:OLD_SUPABASE_SERVICE_KEY="<old service_role key>"
    $env:NEW_SUPABASE_URL="https://NEWREF.supabase.co"
    $env:NEW_SUPABASE_SERVICE_KEY="<new service_role key>"
    python scripts/copy_supabase_storage.py --dry-run     # list only
    python scripts/copy_supabase_storage.py               # copy

Optional: BUCKET (default mineguard-media).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BUCKET = os.environ.get("BUCKET", "mineguard-media")
PAGE = 100


def _env(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        sys.exit(f"Missing environment variable: {name}")
    return v


def _req(method: str, url: str, key: str, *, data: bytes | None = None,
         headers: dict | None = None, timeout: int = 120) -> tuple[int, bytes]:
    h = {"Authorization": f"Bearer {key}", "apikey": key}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def list_all(base: str, key: str, prefix: str = "") -> list[tuple[str, int]]:
    """Recursively list (path, size) of every file under prefix."""
    out: list[tuple[str, int]] = []
    offset = 0
    while True:
        body = json.dumps({"prefix": prefix, "limit": PAGE, "offset": offset,
                           "sortBy": {"column": "name", "order": "asc"}}).encode()
        status, resp = _req("POST", f"{base}/storage/v1/object/list/{BUCKET}", key,
                            data=body, headers={"Content-Type": "application/json"})
        if status != 200:
            sys.exit(f"List failed ({status}) at '{prefix}': {resp[:300]!r}")
        items = json.loads(resp)
        for it in items:
            path = f"{prefix}{it['name']}"
            if it.get("id") is None:  # folder
                out.extend(list_all(base, key, path + "/"))
            else:
                out.append((path, int((it.get("metadata") or {}).get("size") or 0)))
        if len(items) < PAGE:
            return out
        offset += PAGE


def main() -> None:
    dry = "--dry-run" in sys.argv
    old_url, old_key = _env("OLD_SUPABASE_URL").rstrip("/"), _env("OLD_SUPABASE_SERVICE_KEY")
    new_url, new_key = _env("NEW_SUPABASE_URL").rstrip("/"), _env("NEW_SUPABASE_SERVICE_KEY")
    if old_url == new_url:
        sys.exit("OLD and NEW URL are identical - refusing to run.")

    files = list_all(old_url, old_key)
    total = sum(s for _, s in files)
    print(f"Old bucket '{BUCKET}': {len(files)} files, {total/1048576:.1f} MB")
    if dry:
        for p, s in files[:20]:
            print(f"  {s/1024:9.1f} KB  {p}")
        if len(files) > 20:
            print(f"  ... and {len(files)-20} more")
        return

    copied = skipped = failed = 0
    for i, (path, _size) in enumerate(files, 1):
        q = urllib.parse.quote(path)
        # Skip if already in the new bucket (makes re-runs resumable).
        st, _ = _req("HEAD", f"{new_url}/storage/v1/object/{BUCKET}/{q}", new_key, timeout=30)
        if st == 200:
            skipped += 1
            continue
        st, blob = _req("GET", f"{old_url}/storage/v1/object/{BUCKET}/{q}", old_key)
        if st != 200:
            failed += 1
            print(f"[{i}/{len(files)}] DOWNLOAD FAILED ({st}) {path}: {blob[:150]!r}")
            continue
        mime = "application/octet-stream"
        ext = path.rsplit(".", 1)[-1].lower()
        mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                "webp": "image/webp", "mp4": "video/mp4", "webm": "video/webm",
                "mov": "video/quicktime"}.get(ext, mime)
        st, resp = _req("POST", f"{new_url}/storage/v1/object/{BUCKET}/{q}", new_key,
                        data=blob, headers={"Content-Type": mime, "x-upsert": "true"})
        if st in (200, 201):
            copied += 1
            print(f"[{i}/{len(files)}] ok  {path}")
        else:
            failed += 1
            print(f"[{i}/{len(files)}] UPLOAD FAILED ({st}) {path}: {resp[:150]!r}")

    print(f"\nDone. copied={copied} skipped(already there)={skipped} failed={failed}")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
