"""Deterministic scoring. No model touches the rank.

Six capped components sum to at most 100, and one stage adjustment can only take points
away. Each returns its points and a short reason, so the board shows exactly why a team
sits where it does. The model may supply a stage label, but it counts only when its quote
passed the evidence gate, and the points it moves are fixed here in code.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from radar.config import FOUNDER_PATTERNS

CAPS = {
    "traction": 40,       # public pull: GitHub star velocity or an HN launch, whichever is stronger
    "recency": 10,        # how fresh the newest signal is
    "founder": 20,        # PhD, ex-lab, founder title, YC, top school in bios
    "corroboration": 15,  # independent source types that agree this team exists
    "formation": 10,      # looks like a company being formed: org, young org, own domain, launch
    "thesis": 5,          # strength of fit with the thesis areas
}
STAGE_FLOOR = -30         # the stage adjustment is 0 or negative, never below this

# Points the stage adjustment takes away. Formation-stage teams lose nothing.
STAGE_PENALTY = {
    "later_stage": -25,   # raised a Series A or more, or an established company
    "side_project": -15,  # one person's project, student work, no company named
    "research": -12,      # a lab or academic code release
}
STAGE_TEXT = {
    "forming": "company forming", "later_stage": "already funded or established",
    "side_project": "side project, no company", "research": "research release, no company",
}
OLD_ORG_DAYS = 913        # an org account older than 2.5 years predates formation
OLD_ORG_PENALTY = -15
PERSONAL_PENALTY = -8
FUNDING = re.compile(
    r"\b(?:raised|closed|announc\w*|led by|backed by|funding|financing)\b[^.\n]{0,60}\bseries [a-f]\b"
    r"|\bseries [a-f]\b[^.\n]{0,30}\b(?:round|funding|financing|led by)\b", re.I)


def _days_ago(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400)


def _log_ratio(x: float, full_at: float) -> float:
    return 0.0 if x <= 0 else min(1.0, math.log10(1 + x) / math.log10(1 + full_at))


def founder_signals(e: dict) -> list[dict]:
    """Which founder patterns appear in the bios of the people behind the entity."""
    hits: dict[str, dict] = {}
    texts = []
    for r in e["repos"][:3]:
        for p in r.get("people") or []:
            texts.append((p["login"], p["source_url"], f"{p.get('name','')} {p.get('bio','')} {p.get('company','')}"))
        prof = r.get("owner_profile") or {}
        if prof.get("type") == "Organization":
            texts.append((prof["login"], prof["source_url"], f"{prof.get('description','')} {prof.get('bio','')}"))
    for h in e["hn"]:
        texts.append((h["author"], h["source_url"], h["title"]))
    for who, url, t in texts:
        for label, pat, w in FOUNDER_PATTERNS:
            if label not in hits and pat.search(t):
                hits[label] = {"label": label, "who": who, "url": url, "weight": w}
    return list(hits.values())


def traction(e: dict) -> dict:
    """The stronger of two public channels earns up to 30 points, the weaker adds up to 10.
    Star velocity: 100 stars a day is full marks, on a log scale. An HN post: points plus
    comments, 300 is full marks, on a square-root scale. A front-page Launch HN with no repo
    then stands level with a fast repo instead of scoring near zero."""
    v = max((r["star_velocity"] for r in e["repos"]), default=0.0)
    best = max(e["repos"], key=lambda r: r["star_velocity"], default=None)
    top = max(e["hn"], key=lambda h: h["points"] + h.get("comments", 0), default=None)
    pull = (top["points"] + top.get("comments", 0)) if top else 0
    rv = _log_ratio(v, 100)
    rl = min(1.0, math.sqrt(pull / 300)) if pull > 0 else 0.0
    pts = 30 * max(rv, rl) + 10 * min(rv, rl)
    parts = []
    if best:
        parts.append(f"{v:g} stars/day on {best['full_name']} ({best['stars']} in {best['age_days']:.0f} days)")
    if top:
        kind = {"launch_hn": "Launch HN", "show_hn": "Show HN"}.get(top["kind"], "HN post")
        parts.append(f"{kind}, {top['points']} points and {top.get('comments', 0)} comments")
    if best and top:
        parts = parts if rv >= rl else parts[::-1]
        parts[0] += " (counts most)"
    return {"points": pts, "why": "; ".join(parts) or "no repo or launch"}


def _texts(e: dict) -> list[str]:
    """Fetched texts a funding flag may be read from."""
    out = [e.get("homepage_text") or ""]
    out += [f"{h['title']}\n{h.get('text', '')}" for h in e["hn"][:2]]
    for r in e["repos"][:2]:
        out.append(r.get("readme") or "")
        prof = r.get("owner_profile") or {}
        if prof.get("type") == "Organization":
            out.append(f"{prof.get('description') or ''} {prof.get('bio') or ''}")
    return out


def stage(e: dict) -> dict:
    """Formation-stage fit. Code flags come first: a funding round named in a fetched page,
    an org account years older than formation, a personal repo with no company sign. Then
    the model's stage label, used only if its quote passed the evidence gate. The strongest
    single flag sets the points; every flag is listed."""
    flags: list[tuple[int, str]] = []
    for text in _texts(e):
        m = FUNDING.search(text)
        if m:
            flags.append((STAGE_PENALTY["later_stage"], f"names a funding round: \"{' '.join(m.group(0).split())}\""))
            break
    for r in e["repos"][:2]:
        prof = r.get("owner_profile") or {}
        age = _days_ago(prof.get("created_at")) if prof.get("type") == "Organization" else None
        if age is not None and age > OLD_ORG_DAYS:
            flags.append((OLD_ORG_PENALTY, f"org {prof['login']} dates from {prof['created_at'][:4]}, "
                                           f"{age / 365:.1f} years old"))
            break
    personal = (e["repos"] and all(r["owner_type"] != "Organization" for r in e["repos"])
                and not e["domains"] and not e["hiring"] and not any(h["kind"] == "launch_hn" for h in e["hn"]))
    if personal:
        flags.append((PERSONAL_PENALTY, "personal repo with no org, domain, launch or hiring post"))
    lab = (e.get("analysis") or {}).get("stage") or {}
    label = lab.get("label") if lab.get("verified") and lab.get("label") in STAGE_TEXT else None
    if label:
        q = lab["quote"] if len(lab["quote"]) <= 90 else lab["quote"][:87].rsplit(" ", 1)[0] + "..."
        flags.append((STAGE_PENALTY.get(label, 0), f"read as {STAGE_TEXT[label]} ({lab['source_id']}: \"{q}\")"))
    pts = max(STAGE_FLOOR, min((p for p, _ in flags), default=0))
    why = "; ".join(w for _, w in sorted(flags, key=lambda f: f[0])) or "no sign of a funded company or a side project"
    return {"points": float(pts), "why": why, "label": label}


def score(e: dict) -> dict:
    comp: dict[str, dict] = {"traction": traction(e)}

    dates = [r["created_at"] for r in e["repos"]] + [h["created_at"] for h in e["hn"]]
    ages = [a for a in (_days_ago(d) for d in dates) if a is not None]
    newest = min(ages) if ages else None
    rec_pts = 0.0 if newest is None else CAPS["recency"] * max(0.0, min(1.0, (90 - newest) / 76))
    comp["recency"] = {"points": rec_pts,
                       "why": f"newest signal {newest:.0f} days old" if newest is not None else "undated"}

    fs = founder_signals(e)
    comp["founder"] = {
        "points": float(min(CAPS["founder"], sum(f["weight"] for f in fs))),
        "why": ", ".join(f"{f['label']} ({f['who']})" for f in fs) or "no founder signal in bios",
        "signals": fs,
    }

    kinds = set()
    if e["repos"]:
        kinds.add("GitHub")
    if e["hn"]:
        kinds.add("Hacker News")
    if e["papers"]:
        kinds.add("arXiv")
    if e["hiring"] or any(h["kind"] == "hn_job" for h in e["hn"]):
        kinds.add("hiring post")
    if e["domains"]:
        kinds.add("own domain")
    comp["corroboration"] = {
        "points": float(min(CAPS["corroboration"], 5 * max(0, len(kinds) - 1))),
        "why": f"{len(kinds)} source types: {', '.join(sorted(kinds))}",
        "sources": sorted(kinds),
    }

    f_pts, f_why = 0.0, []
    org = next((r for r in e["repos"] if r["owner_type"] == "Organization"), None)
    if org:
        f_pts += 4
        f_why.append(f"org-owned ({org['owner']})")
        org_age = _days_ago((org.get("owner_profile") or {}).get("created_at"))
        if org_age is not None and org_age < 365:
            f_pts += 3
            f_why.append(f"org created {org_age:.0f} days ago")
    if e["domains"]:
        f_pts += 3
        f_why.append(f"own domain {e['domains'][0]}")
    if any(h["kind"] == "launch_hn" for h in e["hn"]):
        f_pts += 4
        f_why.append("company launch on HN")
    if e["hiring"]:
        f_pts += 3
        f_why.append("hiring")
    comp["formation"] = {"points": min(f_pts, CAPS["formation"]), "why": ", ".join(f_why) or "personal project"}

    hits = sum(e["areas"].values())
    comp["thesis"] = {"points": CAPS["thesis"] * min(1.0, hits / 4),
                      "why": ", ".join(list(e["areas"])[:3]) or "no thesis keyword"}

    st = stage(e)
    comp["stage"] = {"points": st["points"], "why": st["why"]}

    for k in comp:
        comp[k]["points"] = round(comp[k]["points"], 1) + 0.0  # + 0.0 turns -0.0 into 0.0
        comp[k]["cap"] = CAPS.get(k, 0)
    total = round(max(0.0, sum(c["points"] for c in comp.values())), 1)
    return {"total": total, "components": comp, "primary_area": next(iter(e["areas"]), "Other"),
            "stage_label": st["label"]}


def order(entities: list[dict]) -> list[dict]:
    """Rescore and sort, highest first, ties broken by id so the order never wobbles."""
    for e in entities:
        e["score"] = score(e)
    return sorted(entities, key=lambda e: (-e["score"]["total"], e["id"]))


def rank(entities: list[dict], per_area_cap: int, n: int) -> list[dict]:
    """Highest score first, with at most per_area_cap teams from any one area, so a hot
    category does not crowd out the rest of the thesis."""
    out, per = [], {}
    for e in order(entities):
        a = e["score"]["primary_area"]
        if per.get(a, 0) >= per_area_cap:
            continue
        per[a] = per.get(a, 0) + 1
        out.append(e)
        if len(out) >= n:
            break
    return out
