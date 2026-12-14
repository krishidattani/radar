"""Build the static board: docs/index.html (data inlined) and docs/data.json."""
from __future__ import annotations

import json

from pathlib import Path

from radar.config import OUT_DIR, PUBLIC_URL, TOP_N_AGENT

TEMPLATE_FILE = Path(__file__).parent / "web" / "index.html"

FIELD_ORDER = ["what", "why_now", "founder", "open_question"]


def _primary_link(e: dict) -> str:
    if e.get("homepage_url"):
        return e["homepage_url"]
    if e["domains"]:
        return f"https://{e['domains'][0]}"
    if e["repos"]:
        r = e["repos"][0]
        return f"https://github.com/{r['owner']}" if r["owner_type"] == "Organization" else r["source_url"]
    if e["hn"]:
        return e["hn"][0]["url"] or e["hn"][0]["source_url"]
    return ""


def clean(s: str | None) -> str:
    """House style: no em dashes anywhere on the page. Quotes get the same typographic
    normalization the evidence gate matches on, so they stay verifiable."""
    return (s or "").replace(" \u2014 ", ", ").replace("\u2014", "-").replace("\u2013", "-").strip()


def _stage(a: dict) -> dict | None:
    """The model's stage label, only when its quote passed the gate."""
    st = a.get("stage") or {}
    if not st.get("verified"):
        return None
    return {"label": st["label"], "quote": clean(st["quote"]), "source_id": st["source_id"],
            "source_url": st["source_url"], "source_kind": st["source_kind"]}


def card(e: dict, rank: int) -> dict:
    a = e.get("analysis") or {}
    claims = {f: [] for f in FIELD_ORDER}
    for c in a.get("claims", []):
        claims.setdefault(c["field"], []).append({
            "text": clean(c["text"]), "quote": clean(c["quote"]), "source_id": c["source_id"],
            "source_url": c["source_url"], "source_kind": c["source_kind"], "source_label": c["source_label"],
        })
    links = []
    for r in e["repos"][:3]:
        links.append({"label": r["full_name"], "url": r["source_url"]})
    for h in e["hn"][:2]:
        links.append({"label": f"HN {h['points']} pts", "url": h["source_url"]})
    for p in e["papers"][:2]:
        links.append({"label": f"arXiv {p['arxiv_id']}", "url": p["source_url"]})
    for hp in e["hiring"][:1]:
        links.append({"label": "hiring post", "url": hp["source_url"]})
    best = e["repos"][0] if e["repos"] else None
    return {
        "rank": rank,
        "id": e["id"],
        "name": clean(a.get("name") or e["name"]),
        "area": (a.get("area") if a.get("area") and a.get("area") != "Other" else e["score"]["primary_area"]),
        "url": _primary_link(e),
        "is_company": a.get("is_company"),
        "stage": _stage(a),
        "score": e["score"]["total"],
        "components": {k: {"points": v["points"], "cap": v["cap"], "why": clean(v["why"])}
                       for k, v in e["score"]["components"].items()},
        "claims": claims,
        "discarded": [{"field": d.get("field"), "text": clean(d.get("text")), "quote": clean(d.get("quote")),
                       "source_id": d.get("source_id"), "reason": d["reason"]} for d in a.get("dropped", [])],
        "links": links,
        "first_seen": e["first_seen"],
        "stars": best["stars"] if best else None,
        "velocity": best["star_velocity"] if best else None,
        "model": a.get("model"),
        "error": a.get("error"),
        "sources": [{"id": s.id, "kind": s.kind, "url": s.url, "label": s.label, "fetched_at": s.fetched_at}
                    for s in (e.get("sources") or {}).values()],
    }


def build(board: list[dict], stats: dict) -> dict:
    cards, filtered, thin = [], [], []
    for e in board:
        a = e.get("analysis")
        if a and not a.get("error") and not a.get("fits_thesis"):
            filtered.append({"name": clean(a.get("name") or e["name"])[:60], "url": _primary_link(e),
                             "score": e["score"]["total"]})
            continue
        if len(cards) < TOP_N_AGENT:
            c = card(e, len(cards) + 1)
            if a and not a.get("error") and not c["claims"].get("what"):
                # Nothing verifiable says what they build, so it does not get a row.
                thin.append({"name": c["name"][:60], "url": c["url"], "score": c["score"]})
                continue
            cards.append(c)
    verified = sum(len(v) for c in cards for v in c["claims"].values())
    discarded = sum(len(c["discarded"]) for c in cards)
    stats = {**stats, "shown": len(cards), "claims_verified": verified, "claims_discarded": discarded,
             "filtered_off_thesis": filtered, "not_enough_evidence": thin}
    data = {"stats": stats, "cards": cards}
    write(data)
    return data


def render(data: dict) -> str:
    html = TEMPLATE_FILE.read_text()
    return (html.replace("__PUBLIC_URL__", PUBLIC_URL)
                .replace("__DATA__", json.dumps(data, separators=(",", ":")).replace("</", "<\\/")))


def write(data: dict) -> None:
    """Atomic: the service may be serving these files while a refresh writes them."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, body in (("data.json", json.dumps(data, indent=1)), ("index.html", render(data))):
        tmp = OUT_DIR / f".{name}.tmp"
        tmp.write_text(body)
        tmp.replace(OUT_DIR / name)
