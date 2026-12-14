"""collectors -> resolution -> deterministic score -> evidence-gated agent -> site"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from radar import agent, site
from radar.collectors import arxiv, github, hn
from radar.config import STATE_FILE, TOP_N_AGENT, load_anthropic_key
from radar.evidence import Source, clean_html_page, clean_markdown
from radar.net import RawLog, get, now_iso
from radar.resolve import GH_URL, resolve
from radar.score import order, rank


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def _repo_from_url(url: str) -> str | None:
    m = GH_URL.search(url or "")
    if m and m.group(2):
        return f"{m.group(1)}/{m.group(2).removesuffix('.git')}"
    return None


def build_sources(e: dict) -> dict[str, Source]:
    srcs: list[Source] = []
    for r in e["repos"][:2]:
        meta = (f"{r['full_name']}\n{r['description']}\nTopics: {', '.join(r['topics'])}\n"
                f"Homepage: {r['homepage']}\nStars: {r['stars']}, created {r['created_at'][:10]}")
        srcs.append(Source("", "GitHub repo", r["source_url"], meta, r["fetched_at"], r["full_name"]))
        if r.get("readme"):
            srcs.append(Source("", "README", r.get("readme_url") or r["source_url"],
                               clean_markdown(r["readme"], 9000 if r is e["repos"][0] else 4000),
                               r.get("readme_fetched_at", r["fetched_at"]), f"{r['full_name']} README"))
    seen_people = set()
    for r in e["repos"][:2]:
        prof = r.get("owner_profile") or {}
        if prof.get("type") == "Organization" and prof["login"] not in seen_people:
            seen_people.add(prof["login"])
            t = "\n".join(x for x in [prof.get("name"), prof.get("description"), prof.get("blog"),
                                      prof.get("location")] if x)
            if t.strip():
                srcs.append(Source("", "GitHub org", prof["source_url"], t, prof["fetched_at"], prof["login"]))
        for p in r.get("people") or []:
            if p["login"] in seen_people:
                continue
            seen_people.add(p["login"])
            t = "\n".join(x for x in [p.get("name"), p.get("bio"), p.get("company"), p.get("location"),
                                      p.get("blog")] if x)
            if t.strip():
                srcs.append(Source("", "GitHub profile", p["source_url"], t, p["fetched_at"], p["login"]))
    for h in e["hn"][:2]:
        srcs.append(Source("", "Hacker News", h["source_url"], f"{h['title']}\n{h['text'][:4000]}",
                           h["fetched_at"], f"HN, {h['points']} points"))
    for p in e["papers"][:2]:
        srcs.append(Source("", "arXiv", p["source_url"], f"{p['title']}\n{p['abstract']}\n{p['comment']}",
                           p["fetched_at"], f"arXiv {p['arxiv_id']}"))
    if e.get("homepage_text"):
        srcs.append(Source("", "Homepage", e["homepage_url"], e["homepage_text"], e["homepage_fetched_at"],
                           e["domains"][0]))
    for hp in e["hiring"][:1]:
        srcs.append(Source("", "Hiring post", hp["source_url"], hp["text"][:3000], hp["fetched_at"],
                           hp.get("thread") or "HN hiring"))
    out = {}
    for i, s in enumerate(srcs, 1):
        s.id = f"S{i}"
        out[s.id] = s
    return out


def fetch_homepage(e: dict) -> None:
    if not e["domains"]:
        return
    d = e["domains"][0]
    status, body, fetched_at = get(f"https://{d}", ttl_hours=48, retries=1)
    if status == 200 and body:
        txt = clean_html_page(body)
        if len(txt) > 80:
            e["homepage_text"], e["homepage_url"], e["homepage_fetched_at"] = txt, f"https://{d}", fetched_at


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"first_seen": {}, "runs": []}


def run(skip_agent: bool = False) -> dict:
    t0 = time.time()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    raw = RawLog(run_id)

    log("collect: GitHub topic search")
    repos = github.search_topics(raw)
    rejected = dict(getattr(github.search_topics, "rejected", {}))
    log(f"  {len(repos)} repos kept, rejected {rejected}")
    log("collect: Hacker News")
    posts = hn.collect(raw)
    hiring = hn.whos_hiring(raw)
    log(f"  {len(posts)} thesis posts, {len(hiring)} hiring posts")
    log("collect: arXiv")
    papers = arxiv.collect(raw)
    log(f"  {len(papers)} papers with code or project links")

    # Follow links out of HN and arXiv into GitHub so they can corroborate.
    extra = set()
    for h in posts:
        for u in [h["url"]] + (h.get("links") or []):
            fn = _repo_from_url(u)
            if fn:
                extra.add((fn, "hn"))
    for p in papers:
        for fn in p["github_repos"]:
            extra.add((fn, "arxiv"))
    extra = [(fn, via) for fn, via in extra if fn not in repos]
    log(f"resolve: fetching {len(extra)} repos linked from HN and arXiv")
    with ThreadPoolExecutor(8) as ex:
        for rec in ex.map(lambda x: github.fetch_repo(x[0], raw, x[1]), extra):
            if rec and not rec.pop("junk", None) and rec["full_name"] not in repos:
                repos[rec["full_name"]] = rec

    log(f"resolve: owner profiles for {len(repos)} repos")
    owners = sorted({r["owner"] for r in repos.values()})
    with ThreadPoolExecutor(8) as ex:
        profiles = dict(zip(owners, ex.map(github.fetch_user, owners)))
    for r in repos.values():
        r["owner_profile"] = profiles.get(r["owner"])

    entities = resolve(list(repos.values()), papers, posts, hiring)
    log(f"resolve: {len(entities)} entities")

    # First pass rank, then enrich a short list with people and READMEs, then rank again.
    short = rank(entities, per_area_cap=18, n=90)
    log(f"enrich: {len(short)} candidates (contributors, bios, READMEs, homepages)")

    def enrich(e):
        for r in e["repos"][:2]:
            github.enrich(r, raw)
        fetch_homepage(e)
        return e

    with ThreadPoolExecutor(8) as ex:
        short = list(ex.map(enrich, short))
    board = rank(short, per_area_cap=9, n=TOP_N_AGENT + 35)

    state = load_state()
    today = datetime.now(timezone.utc).date().isoformat()
    for e in entities:
        state["first_seen"].setdefault(e["id"], today)

    stats = {
        "run_id": run_id,
        "generated_at": now_iso(),
        "records": dict(raw.counts),
        "records_total": sum(raw.counts.values()),
        "repos_rejected": rejected,
        "entities": len(entities),
        "multi_source_entities": sum(1 for e in entities if len(e["keys"]) > 1 or (e["repos"] and e["hn"]) or e["papers"]),
        "enriched": len(short),
    }

    results = [None] * len(board)
    budget = None
    sources_by = [build_sources(e) for e in board]
    if not skip_agent:
        key = load_anthropic_key()
        if not key:
            log("agent: no ANTHROPIC_API_KEY found, skipping the agent pass")
        else:
            log(f"agent: analyzing {len(board)} candidates")
            results, budget = agent.run_all(list(zip(board, sources_by)), key)
    for e, res, srcs in zip(board, results, sources_by):
        e["analysis"] = res
        e["sources"] = srcs
        e["first_seen"] = state["first_seen"].get(e["id"], today)
    # Score again now that verified stage labels exist. Same formula, same tie-break.
    board = order(board)

    stats.update({
        "agent_calls": budget.calls if budget else 0,
        "agent_cached": budget.cached if budget else 0,
        "models": budget.models if budget else {},
        "input_tokens": budget.input_tokens if budget else 0,
        "output_tokens": budget.output_tokens if budget else 0,
        "cost_usd": round(budget.cost, 4) if budget else 0.0,
        "cost_cap_usd": budget.cap if budget else None,
    })
    stats["duration_s"] = round(time.time() - t0)
    data = site.build(board, stats)
    stats = data["stats"]
    state["runs"] = (state.get("runs", []) + [{k: stats[k] for k in (
        "run_id", "records_total", "entities", "claims_verified", "claims_discarded", "cost_usd")}])[-60:]
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=1, sort_keys=True))
    log(f"done in {time.time() - t0:.0f}s: {stats['shown']} teams on the board, "
        f"{stats['claims_verified']} claims verified, {stats['claims_discarded']} discarded, "
        f"${stats['cost_usd']:.3f}")
    return data
