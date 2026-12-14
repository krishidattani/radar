"""One web service: the board at /, the data at /data.json, the MCP endpoint at /mcp, /healthz.

Read only and public. A per-IP rate limit keeps one caller from starving the rest. A background
loop refreshes the data once a day, under a lock and the model spend cap.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import traceback
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from radar.config import OUT_DIR, ROOT, STATE_FILE

SEED_DIR = Path(os.environ.get("RADAR_SEED", ROOT / "docs"))
REFRESH_HOURS = float(os.environ.get("RADAR_REFRESH_HOURS", "24"))

# ---------- data ----------

_cache: dict = {"mtime": None, "data": None}
_run_lock = threading.Lock()
_status = {"refresh": "idle", "last_error": None, "last_refresh_started": None}


def seed() -> None:
    """First boot on an empty volume: copy the bundled run output so the board is never empty."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    def stamp(d: Path) -> str:
        try:
            return json.loads((d / "data.json").read_text())["stats"].get("generated_at") or ""
        except Exception:
            return ""
    if SEED_DIR.resolve() != OUT_DIR.resolve() and (SEED_DIR / "data.json").exists():
        # A bundled run at least as new as the volume's replaces it (a redeploy ships fixes).
        fresh = not (OUT_DIR / "data.json").exists() or stamp(SEED_DIR) >= stamp(OUT_DIR)
        for name in ("index.html", "data.json"):
            if fresh and (SEED_DIR / name).exists():
                shutil.copy(SEED_DIR / name, OUT_DIR / name)
    if not STATE_FILE.exists() and (SEED_DIR / "state.json").exists():
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(SEED_DIR / "state.json", STATE_FILE)


def data() -> dict:
    p = OUT_DIR / "data.json"
    try:
        m = p.stat().st_mtime
    except FileNotFoundError:
        return {"stats": {}, "cards": []}
    if _cache["mtime"] != m:
        _cache["data"] = json.loads(p.read_text())
        _cache["mtime"] = m
    return _cache["data"]


def _summary(c: dict) -> dict:
    what = next((x["text"] for x in c["claims"].get("what", [])), None)
    return {
        "id": c["id"], "rank": c["rank"], "name": c["name"], "thesis_area": c["area"], "url": c["url"],
        "what_they_build": what, "score": c["score"],
        "score_breakdown": {k: {"points": v["points"], "max": v["cap"], "why": v["why"]}
                            for k, v in c["components"].items()},
        "verified_claims": sum(len(v) for v in c["claims"].values()),
        "discarded_claims": len(c["discarded"]), "first_seen": c["first_seen"],
    }


# ---------- MCP ----------

mcp = FastMCP(
    "Radar",
    instructions=(
        "Radar ranks breakout technical teams in AI, robotics, defense, energy, semiconductors and "
        "manufacturing from GitHub, Hacker News, arXiv and hiring signals. The rank is deterministic. "
        "Every claim about a team carries a verbatim quote and the URL it was checked against."
    ),
    stateless_http=True,
    json_response=True,
    streamable_http_path="/mcp",
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


@mcp.tool()
def latest_companies(thesis_area: str | None = None, limit: int = 10) -> dict:
    """List the teams on the latest Radar board, best first, with the score breakdown.

    thesis_area: optional filter, for example "Robotics", "Autonomy and defense", "Energy",
    "Semiconductors", "Manufacturing", "AI infrastructure", "AI agents and models". Case does not matter.
    limit: how many to return, 1 to 50. Defaults to 10.
    """
    d = data()
    cards = d["cards"]
    if thesis_area:
        t = thesis_area.strip().lower()
        cards = [c for c in cards if t in c["area"].lower()]
    limit = max(1, min(50, int(limit or 10)))
    return {
        "generated_at": d["stats"].get("generated_at"),
        "thesis_areas": sorted({c["area"] for c in d["cards"]}),
        "companies": [_summary(c) for c in cards[:limit]],
    }


@mcp.tool()
def search_companies(query: str) -> dict:
    """Search the latest board by name, domain, repo, area or any verified claim text.
    Returns matching teams with their score. Use get_company for the full evidence."""
    q = (query or "").strip().lower()
    if not q:
        return {"companies": []}
    hits = []
    for c in data()["cards"]:
        hay = " ".join([c["name"], c["area"], c["url"], c["id"]]
                       + [l["label"] for l in c["links"]]
                       + [x["text"] for v in c["claims"].values() for x in v]).lower()
        if all(w in hay for w in q.split()):
            hits.append(_summary(c))
    return {"query": query, "companies": hits}


@mcp.tool()
def get_company(id: str) -> dict:
    """Everything Radar holds on one team: each verified claim with its verbatim quote and source URL,
    the claims that were discarded because their quote could not be found, the score breakdown,
    links and the sources that were read. id comes from latest_companies or search_companies
    (for example "gh:hebbian-robotics" or "dom:norirobotics.com"). A name also works."""
    cards = data()["cards"]
    key = (id or "").strip().lower()
    c = next((c for c in cards if c["id"].lower() == key), None) or \
        next((c for c in cards if c["name"].lower() == key), None)
    if not c:
        return {"error": f"no company with id {id!r} on the latest board"}
    out = _summary(c)
    out["claims"] = {f: [{"claim": x["text"], "quote": x["quote"], "source_url": x["source_url"],
                          "source_kind": x["source_kind"]} for x in v] for f, v in c["claims"].items()}
    out["discarded"] = {"count": len(c["discarded"]),
                        "items": [{"claim": x["text"], "reason": x["reason"]} for x in c["discarded"]]}
    out["links"] = c["links"]
    out["sources_read"] = c.get("sources", [])
    return out


@mcp.tool()
def run_stats() -> dict:
    """How the latest run went: records pulled per source, teams resolved, claims verified and
    discarded, model tokens and cost, run time, and when it ran."""
    s = dict(data().get("stats", {}))
    s.pop("filtered_off_thesis", None)
    s["refresh"] = dict(_status)
    return s


# ---------- web ----------

app = mcp.streamable_http_app()


async def index(request: Request) -> Response:
    p = OUT_DIR / "index.html"
    if not p.exists():
        return PlainTextResponse("No run yet.", status_code=503)
    return FileResponse(p, media_type="text/html", headers={"Cache-Control": "public, max-age=300"})


async def data_json(request: Request) -> Response:
    p = OUT_DIR / "data.json"
    if not p.exists():
        return JSONResponse({"error": "no run yet"}, status_code=503)
    return FileResponse(p, media_type="application/json", headers={"Cache-Control": "public, max-age=300"})


async def healthz(request: Request) -> Response:
    s = data().get("stats", {})
    return JSONResponse({"ok": True, "generated_at": s.get("generated_at"), "teams": s.get("shown"),
                         "refresh": _status["refresh"]})


WEB = Path(__file__).parent / "web"
ICONS = {"/favicon-32.png": "favicon-32.png", "/favicon.ico": "favicon-32.png",
         "/favicon-512.png": "favicon-512.png", "/apple-touch-icon.png": "apple-touch-icon.png"}


async def icon(request: Request) -> Response:
    return FileResponse(WEB / ICONS[request.url.path], media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})


for _path in ICONS:
    app.add_route(_path, icon, methods=["GET", "HEAD"])
app.add_route("/", index, methods=["GET", "HEAD"])
app.add_route("/index.html", index, methods=["GET", "HEAD"])
app.add_route("/data.json", data_json, methods=["GET", "HEAD"])
app.add_route("/healthz", healthz, methods=["GET", "HEAD"])


class RateLimit:
    """Sliding window per client IP. /mcp gets 60 requests a minute, pages 240."""

    def __init__(self, app, mcp_per_min: int = 60, web_per_min: int = 240):
        self.app = app
        self.limits = {"mcp": mcp_per_min, "web": web_per_min}
        self.hits: dict[tuple[str, str], deque] = defaultdict(deque)
        self.lock = threading.Lock()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/healthz":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        fwd = headers.get(b"x-forwarded-for", b"").decode().split(",")[0].strip()
        ip = fwd or (scope.get("client") or ("?",))[0]
        bucket = "mcp" if scope["path"].startswith("/mcp") else "web"
        now = time.monotonic()
        with self.lock:
            q = self.hits[(ip, bucket)]
            while q and now - q[0] > 60:
                q.popleft()
            over = len(q) >= self.limits[bucket]
            if not over:
                q.append(now)
            if len(self.hits) > 20000:
                self.hits.clear()
        if over:
            resp = JSONResponse({"error": "rate limited, try again in a minute"}, status_code=429,
                                headers={"Retry-After": "60"})
            return await resp(scope, receive, send)
        return await self.app(scope, receive, send)


# ---------- daily refresh ----------

def _age_hours() -> float:
    ts = data().get("stats", {}).get("generated_at")
    if not ts:
        return 1e9
    return (datetime.now(timezone.utc) - datetime.fromisoformat(ts)).total_seconds() / 3600


def refresh_once() -> None:
    if not _run_lock.acquire(blocking=False):
        return
    try:
        _status.update(refresh="running", last_refresh_started=datetime.now(timezone.utc).isoformat())
        from radar.pipeline import run
        run()
        _status.update(refresh="idle", last_error=None)
    except Exception as ex:  # a failed refresh keeps serving the last good board
        _status.update(refresh="failed", last_error=f"{type(ex).__name__}: {ex}")
        traceback.print_exc()
    finally:
        _run_lock.release()


def refresh_loop() -> None:
    time.sleep(30)
    while True:
        if not os.environ.get("GITHUB_TOKEN"):
            _status["refresh"] = "disabled: set GITHUB_TOKEN to refresh"
        elif _age_hours() >= REFRESH_HOURS:
            refresh_once()
        time.sleep(600)


def main() -> None:
    seed()
    if os.environ.get("RADAR_REFRESH", "1") != "0":
        threading.Thread(target=refresh_loop, daemon=True).start()
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(RateLimit(app), host="0.0.0.0", port=port, proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
