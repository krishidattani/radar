"""Entity resolution: many records, one team.

Records are linked through shared keys. A GitHub owner is `gh:<login>`, a company website is
`dom:<domain>`. A repo links its owner to its homepage, an org links to its blog, a Show HN
post links to the domain or repo it points at, a paper links to the repos in its abstract.
Connected keys become one entity (union-find).
"""
from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlparse

from radar.config import AREAS, GENERIC_DOMAINS, classify

GH_URL = re.compile(r"github\.com/([A-Za-z0-9_.-]+)(?:/([A-Za-z0-9_.-]+))?", re.I)
GH_PAGES = re.compile(r"^([a-z0-9-]+)\.github\.io$", re.I)
NOT_OWNERS = {"orgs", "features", "sponsors", "topics", "search", "marketplace", "about", "apps"}


def domain_of(url: str) -> str:
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    try:
        d = urlparse(url).netloc.lower().split(":")[0]
    except ValueError:
        return ""
    return d.removeprefix("www.")


def key_for_url(url: str) -> str | None:
    """Map any URL to an entity key, or None if it is a generic host."""
    m = GH_URL.search(url or "")
    if m and m.group(1).lower() not in NOT_OWNERS:
        return f"gh:{m.group(1).lower()}"
    d = domain_of(url)
    if not d:
        return None
    pm = GH_PAGES.match(d)
    if pm:
        return f"gh:{pm.group(1).lower()}"
    if any(d == g or d.endswith("." + g) for g in GENERIC_DOMAINS):
        return None
    # collapse subdomains like app.foo.com / docs.foo.com to foo.com
    parts = d.split(".")
    if len(parts) > 2 and parts[-2] not in {"co", "com", "ac", "org"}:
        d = ".".join(parts[-2:])
    return f"dom:{d}"


class UF:
    def __init__(self):
        self.p: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def repo_keys(r: dict) -> list[str]:
    keys = [f"gh:{r['owner'].lower()}"]
    hk = key_for_url(r.get("homepage", ""))
    if hk:
        keys.append(hk)
    prof = r.get("owner_profile") or {}
    if prof.get("type") == "Organization":
        bk = key_for_url(prof.get("blog", ""))
        if bk:
            keys.append(bk)
    return keys


def hn_keys(h: dict) -> list[str]:
    keys = []
    k = key_for_url(h.get("url", ""))
    if k:
        keys.append(k)
    # Text posts (most Launch HN) carry the company site and repo as links in the body.
    if h["kind"] == "launch_hn" or not k:
        for u in h.get("links", []):
            k2 = key_for_url(u)
            if k2 and k2 not in keys:
                keys.append(k2)
    return keys or [f"hn:{h['id']}"]


def paper_keys(p: dict) -> list[str]:
    keys = [f"gh:{fn.split('/')[0].lower()}" for fn in p.get("github_repos", [])]
    for u in p.get("links", []):
        k = key_for_url(u)
        if k and k.startswith("dom:"):
            keys.append(k)
    return keys or [f"arxiv:{p['arxiv_id']}"]


LAUNCH_NAME = re.compile(r"^(?:Show|Launch) HN:\s*(.+?)(?:\s+\((?:YC|yc)[^)]*\))?\s*(?:[-\u2013\u2014:|,]\s|$)")


def hn_name(title: str) -> str:
    m = LAUNCH_NAME.match(title or "")
    name = m.group(1).strip() if m else (title or "")
    return name[:60]


def resolve(repos: list[dict], papers: list[dict], posts: list[dict], hiring: list[dict]) -> list[dict]:
    uf = UF()
    recs: list[tuple[str, dict, list[str]]] = []
    for r in repos:
        recs.append(("repo", r, repo_keys(r)))
    for p in papers:
        recs.append(("paper", p, paper_keys(p)))
    for h in posts:
        recs.append(("hn", h, hn_keys(h)))
    for _, _, keys in recs:
        for k in keys:
            uf.find(k)
        for k in keys[1:]:
            uf.union(keys[0], k)

    groups: dict[str, dict] = {}
    for kind, rec, keys in recs:
        root = uf.find(keys[0])
        g = groups.setdefault(root, {"keys": set(), "repos": [], "papers": [], "hn": [], "hiring": []})
        g["keys"].update(keys)
        {"repo": g["repos"], "paper": g["papers"], "hn": g["hn"]}[kind].append(rec)

    # Hiring posts only attach to entities that already exist (by domain or GitHub link).
    key_to_root = {k: r for r, g in groups.items() for k in g["keys"]}
    for post in hiring:
        hit = set()
        for u in post.get("links", []):
            k = key_for_url(u)
            if k and k in key_to_root:
                hit.add(key_to_root[k])
        for root in hit:
            groups[root]["hiring"].append(post)

    entities = []
    for root, g in groups.items():
        # An entity needs at least one repo or one HN post; papers alone are research, not teams.
        if not g["repos"] and not g["hn"]:
            continue
        g["repos"].sort(key=lambda r: -r["star_velocity"])
        text = " ".join(
            [f"{r['name']} {r['description']} {' '.join(r['topics'])}" for r in g["repos"]]
            + [f"{h['title']} {h['text'][:600]}" for h in g["hn"]]
            + [f"{p['title']} {p['abstract']}" for p in g["papers"]]
        )
        areas = Counter()
        for r in g["repos"]:
            for t in r["topics"]:
                for area, spec in AREAS.items():
                    if t in spec["topics"]:
                        areas[area] += 2
        areas.update(classify(text))
        domains = sorted(k[4:] for k in g["keys"] if k.startswith("dom:"))
        owners = sorted(k[3:] for k in g["keys"] if k.startswith("gh:"))
        entities.append({
            "id": root,
            "keys": sorted(g["keys"]),
            "name": _name(g),
            "domains": domains,
            "gh_owners": owners,
            "repos": g["repos"],
            "papers": g["papers"],
            "hn": sorted(g["hn"], key=lambda h: -h["points"]),
            "hiring": g["hiring"],
            "areas": dict(areas.most_common()),
        })
    return entities


def _name(g: dict) -> str:
    launches = [h for h in g["hn"] if h["kind"] == "launch_hn"]
    if launches:
        return hn_name(launches[0]["title"])
    if g["repos"]:
        r = g["repos"][0]
        prof = r.get("owner_profile") or {}
        if r["owner_type"] == "Organization":
            return prof.get("name") or r["owner"]
        return r["name"]
    if g["hn"]:
        return hn_name(g["hn"][0]["title"])
    return "unknown"
