"""Hacker News (Algolia): Show HN and Launch HN posts in thesis areas, plus hiring signal."""
from __future__ import annotations

import html
import re
import time
from urllib.parse import urlparse

from radar.config import HN_LOOKBACK_DAYS, classify
from radar.net import RawLog, get_json

ALGOLIA = "https://hn.algolia.com/api/v1"
TAG = re.compile(r"<[^>]+>")


def strip_html(s: str) -> str:
    s = re.sub(r"<p>", "\n\n", s or "")
    s = TAG.sub("", s)
    return html.unescape(s).strip()


def domain(url: str) -> str:
    try:
        d = urlparse(url).netloc.lower()
    except ValueError:
        return ""
    return d.removeprefix("www.")


def _search(tags: str, since: int, min_points: int, query: str = "") -> tuple[list, str]:
    hits, fetched_at = [], ""
    for page in range(5):
        data, fetched_at = get_json(f"{ALGOLIA}/search_by_date",
                                    params={"tags": tags, "query": query, "hitsPerPage": 1000, "page": page,
                                            "numericFilters": f"created_at_i>{since},points>={min_points}"})
        if not data:
            break
        hits += data.get("hits", [])
        if page + 1 >= data.get("nbPages", 1):
            break
    return hits, fetched_at


def _search_jobs(since: int) -> tuple[list, str]:
    data, fetched_at = get_json(f"{ALGOLIA}/search_by_date",
                                params={"tags": "job", "hitsPerPage": 1000,
                                        "numericFilters": f"created_at_i>{since}"})
    return (data or {}).get("hits", []), fetched_at


def collect(log: RawLog) -> list[dict]:
    since = int(time.time()) - HN_LOOKBACK_DAYS * 86400
    out: dict[str, dict] = {}
    for tags, min_points in [("show_hn", 8), ("launch_hn", 1), ("job", 0)]:
        hits, fetched_at = _search(tags, since, min_points) if tags != "job" else _search_jobs(since)
        for h in hits:
            title = h.get("title") or ""
            text = strip_html(h.get("story_text") or "")
            url = h.get("url") or ""
            areas = classify(f"{title} {text}")
            title_areas = classify(title)
            # Thesis keyword must be in the title, or appear more than once in the body.
            if not title_areas and sum(areas.values()) < 2:
                continue
            kind = {"show_hn": "show_hn", "launch_hn": "launch_hn", "job": "hn_job"}[tags]
            if kind == "show_hn" and title.lower().startswith("launch hn"):
                kind = "launch_hn"
            rec = {
                "kind": kind,
                "id": h["objectID"],
                "title": title,
                "text": text,
                "url": url,
                "links": [html.unescape(u) for u in re.findall(r'href="([^"]+)"', h.get("story_text") or "")],
                "domain": domain(url),
                "points": h.get("points") or 0,
                "comments": h.get("num_comments") or 0,
                "author": h.get("author"),
                "created_at": h.get("created_at"),
                "areas": areas,
                "source_url": f"https://news.ycombinator.com/item?id={h['objectID']}",
                "fetched_at": fetched_at,
            }
            if rec["id"] not in out:
                out[rec["id"]] = rec
                log.write("hn", rec)
    return list(out.values())


def whos_hiring(log: RawLog) -> list[dict]:
    """Top-level comments from the latest 'Ask HN: Who is hiring?' thread."""
    data, _ = get_json(f"{ALGOLIA}/search_by_date",
                       params={"tags": "story,author_whoishiring", "query": "who is hiring", "hitsPerPage": 5})
    if not data or not data.get("hits"):
        return []
    story = next((h for h in data["hits"] if "who is hiring" in (h.get("title") or "").lower()), None)
    if not story:
        return []
    sid = story["objectID"]
    out = []
    for page in range(3):
        cdata, fetched_at = get_json(f"{ALGOLIA}/search",
                                     params={"tags": f"comment,story_{sid}", "hitsPerPage": 1000, "page": page})
        if not cdata:
            break
        for c in cdata.get("hits", []):
            if str(c.get("parent_id")) != str(sid):
                continue
            text = strip_html(c.get("comment_text") or "")
            rec = {
                "kind": "hiring_post",
                "id": c["objectID"],
                "thread": story.get("title"),
                "text": text,
                "first_line": text.split("\n")[0][:300],
                "links": re.findall(r"https?://[^\s<>\"')]+", c.get("comment_text") or ""),
                "created_at": c.get("created_at"),
                "source_url": f"https://news.ycombinator.com/item?id={c['objectID']}",
                "fetched_at": fetched_at,
            }
            rec["domains"] = sorted({domain(html.unescape(u)) for u in rec["links"]} - {""})
            out.append(rec)
            log.write("hn_hiring", rec)
        if page + 1 >= cdata.get("nbPages", 1):
            break
    return out
