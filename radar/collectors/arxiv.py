"""arXiv: recent papers in thesis categories that ship code or a project page."""
from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET

from radar.config import classify
from radar.net import RawLog, get

NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
LINK = re.compile(r"https?://[^\s,;)\]}>\"']+")
GH = re.compile(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")

# (category, how many of the newest to pull, require a thesis keyword)
QUERIES = [("cs.RO", 300, False), ("cs.AR", 120, False), ("eess.SY", 200, True), ("cs.LG", 400, True)]


def _clean_link(u: str) -> str:
    return u.rstrip(".").rstrip("/")


def collect(log: RawLog) -> list[dict]:
    papers: dict[str, dict] = {}
    for cat, n, need_kw in QUERIES:
        status, body, fetched_at = get("http://export.arxiv.org/api/query",
                                       params={"search_query": f"cat:{cat}", "sortBy": "submittedDate",
                                               "sortOrder": "descending", "max_results": n},
                                       ttl_hours=12)
        if status != 200:
            continue
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            continue
        for e in root.findall("a:entry", NS):
            aid = (e.findtext("a:id", "", NS) or "").rsplit("/", 1)[-1]
            title = " ".join((e.findtext("a:title", "", NS) or "").split())
            summary = " ".join((e.findtext("a:summary", "", NS) or "").split())
            comment = " ".join((e.findtext("arxiv:comment", "", NS) or "").split())
            blob = f"{summary} {comment}"
            links = [_clean_link(u) for u in LINK.findall(blob)]
            links = [u for u in links if "arxiv.org" not in u and "doi.org" not in u]
            if not links:
                continue
            areas = classify(f"{title} {summary}")
            if need_kw and not areas:
                continue
            gh = []
            for u in links:
                m = GH.search(u)
                if m:
                    repo = m.group(2).removesuffix(".git")
                    gh.append(f"{m.group(1)}/{repo}")
            rec = {
                "kind": "paper",
                "arxiv_id": aid,
                "title": title,
                "abstract": summary,
                "comment": comment,
                "authors": [a.findtext("a:name", "", NS) for a in e.findall("a:author", NS)],
                "published": e.findtext("a:published", "", NS),
                "categories": [c.get("term") for c in e.findall("a:category", NS)],
                "links": links,
                "github_repos": sorted(set(gh)),
                "areas": areas,
                "source_url": f"https://arxiv.org/abs/{aid}",
                "fetched_at": fetched_at,
            }
            if aid not in papers:
                papers[aid] = rec
                log.write("arxiv", rec)
        time.sleep(3)
    return list(papers.values())
