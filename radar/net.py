"""HTTP with a small on-disk cache, and raw record logging.

Every record a collector emits carries the URL it came from and when it was fetched,
so any number on the board can be traced back to a request.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from radar.config import CACHE_DIR, RAW_DIR

UA = "Radar/0.1 (Achala Labs research crawler; https://www.achalalabs.com)"
_client = httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": UA})
_gh_token: str | None = None


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def github_token() -> str | None:
    global _gh_token
    if _gh_token is None:
        _gh_token = os.environ.get("GITHUB_TOKEN") or ""
        if not _gh_token:
            try:
                _gh_token = subprocess.run(["gh", "auth", "token"], capture_output=True,
                                           text=True, timeout=10).stdout.strip()
            except Exception:
                _gh_token = ""
    return _gh_token or None


def _cache_path(url: str, accept: str) -> Path:
    h = hashlib.sha256((url + "|" + accept).encode()).hexdigest()[:32]
    return CACHE_DIR / h[:2] / h


def get(url: str, *, accept: str = "", ttl_hours: float = 12, params: dict | None = None,
        retries: int = 3) -> tuple[int, str, str]:
    """GET a URL. Returns (status, body, fetched_at). Cached on disk for ttl_hours."""
    if params:
        url = str(httpx.URL(url, params=params))
    cp = _cache_path(url, accept)
    if cp.exists() and (time.time() - cp.stat().st_mtime) < ttl_hours * 3600:
        d = json.loads(cp.read_text())
        return d["status"], d["body"], d["fetched_at"]
    headers = {}
    if accept:
        headers["Accept"] = accept
    if "api.github.com" in url and github_token():
        headers["Authorization"] = f"Bearer {github_token()}"
    status, body = 0, ""
    for attempt in range(retries):
        try:
            r = _client.get(url, headers=headers)
            status, body = r.status_code, r.text
            if status == 403 and "rate limit" in body.lower() and "api.github.com" in url:
                reset = int(r.headers.get("x-ratelimit-reset", time.time() + 30))
                wait = max(5, min(70, reset - time.time() + 2))
                time.sleep(wait)
                continue
            if status in (429, 502, 503, 504):
                time.sleep(3 * (attempt + 1))
                continue
            break
        except httpx.HTTPError:
            time.sleep(2 * (attempt + 1))
    fetched_at = now_iso()
    if status in (200, 404):
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text(json.dumps({"status": status, "body": body, "fetched_at": fetched_at}))
    return status, body, fetched_at


def get_json(url: str, **kw):
    status, body, fetched_at = get(url, **kw)
    if status != 200:
        return None, fetched_at
    try:
        return json.loads(body), fetched_at
    except json.JSONDecodeError:
        return None, fetched_at


class RawLog:
    """Append-only JSONL per source. One line per record, with source URL and fetched_at."""

    def __init__(self, run_id: str):
        self.dir = RAW_DIR / run_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.counts: dict[str, int] = {}

    def write(self, source: str, record: dict) -> None:
        assert "source_url" in record and "fetched_at" in record
        with open(self.dir / f"{source}.jsonl", "a") as f:
            f.write(json.dumps(record) + "\n")
        self.counts[source] = self.counts.get(source, 0) + 1
