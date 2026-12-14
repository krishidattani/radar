"""GitHub: new repos in thesis topics, their star velocity, owners and the people behind them."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone

from radar.config import AREAS, BIG_ORGS, JUNK_DESC, JUNK_NAME, LOOKBACK_DAYS
from radar.net import RawLog, get_json

API = "https://api.github.com"


def _days_since(iso: str) -> float:
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return max(1.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400)


def is_junk(repo: dict) -> str | None:
    owner = repo["owner"]["login"].lower()
    if owner in BIG_ORGS:
        return "big company org"
    if repo.get("fork"):
        return "fork"
    if repo.get("archived"):
        return "archived"
    stars, forks = repo.get("stargazers_count", 0), repo.get("forks_count", 0)
    if stars >= 500 and forks < stars * 0.01:
        return "inflated star pattern (forks under 1% of stars)"
    if JUNK_NAME.search(repo["name"]):
        return "list/tutorial/course name"
    if JUNK_DESC.search(repo.get("description") or ""):
        return "list/tutorial/course description"
    return None


def repo_record(repo: dict, fetched_at: str, via: str) -> dict:
    created = repo["created_at"]
    age = _days_since(created)
    return {
        "kind": "repo",
        "full_name": repo["full_name"],
        "owner": repo["owner"]["login"],
        "owner_type": repo["owner"].get("type", "User"),
        "name": repo["name"],
        "description": repo.get("description") or "",
        "homepage": repo.get("homepage") or "",
        "topics": repo.get("topics") or [],
        "language": repo.get("language") or "",
        "stars": repo.get("stargazers_count", 0),
        "forks": repo.get("forks_count", 0),
        "created_at": created,
        "pushed_at": repo.get("pushed_at"),
        "age_days": round(age, 1),
        "star_velocity": round(repo.get("stargazers_count", 0) / age, 2),
        "source_url": repo["html_url"],
        "api_url": f"{API}/repos/{repo['full_name']}",
        "fetched_at": fetched_at,
        "via": via,
    }


def search_topics(log: RawLog, min_stars: int = 10) -> dict[str, dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)).date().isoformat()
    repos: dict[str, dict] = {}
    rejected: dict[str, int] = {}
    for area, spec in AREAS.items():
        for topic in spec["topics"]:
            q = f"topic:{topic} created:>={since} stars:>={min_stars} fork:false"
            data, fetched_at = get_json(f"{API}/search/repositories",
                                        params={"q": q, "sort": "stars", "order": "desc", "per_page": 50},
                                        accept="application/vnd.github+json")
            if not data:
                continue
            for item in data.get("items", []):
                why = is_junk(item)
                if why:
                    rejected[why] = rejected.get(why, 0) + 1
                    continue
                fn = item["full_name"]
                if fn not in repos:
                    rec = repo_record(item, fetched_at, f"topic:{topic}")
                    rec["source_url_query"] = f"https://github.com/search?q={q.replace(' ', '+')}&s=stars"
                    repos[fn] = rec
                    log.write("github_repos", rec)
    search_topics.rejected = rejected  # type: ignore[attr-defined]
    return repos


def fetch_repo(full_name: str, log: RawLog, via: str) -> dict | None:
    data, fetched_at = get_json(f"{API}/repos/{full_name}", accept="application/vnd.github+json")
    if not data or "full_name" not in data:
        return None
    rec = repo_record(data, fetched_at, via)
    rec["junk"] = is_junk(data)
    log.write("github_repos", rec)
    return rec


def fetch_readme(full_name: str) -> tuple[str, str, str]:
    """Returns (text, html_url, fetched_at)."""
    data, fetched_at = get_json(f"{API}/repos/{full_name}/readme", accept="application/vnd.github+json")
    if not data or "content" not in data:
        return "", f"https://github.com/{full_name}", fetched_at
    try:
        text = base64.b64decode(data["content"]).decode("utf-8", "replace")
    except Exception:
        text = ""
    return text, data.get("html_url") or f"https://github.com/{full_name}", fetched_at


def fetch_user(login: str) -> dict | None:
    data, fetched_at = get_json(f"{API}/users/{login}", accept="application/vnd.github+json")
    if not data or "login" not in data:
        return None
    return {
        "kind": "person",
        "login": data["login"],
        "type": data.get("type"),
        "name": data.get("name") or "",
        "bio": data.get("bio") or "",
        "company": data.get("company") or "",
        "blog": data.get("blog") or "",
        "location": data.get("location") or "",
        "twitter": data.get("twitter_username") or "",
        "followers": data.get("followers", 0),
        "public_repos": data.get("public_repos", 0),
        "created_at": data.get("created_at"),
        "description": data.get("description") or "",  # orgs
        "source_url": data.get("html_url") or f"https://github.com/{login}",
        "fetched_at": fetched_at,
    }


def fetch_contributors(full_name: str, n: int = 3) -> list[str]:
    data, _ = get_json(f"{API}/repos/{full_name}/contributors", params={"per_page": 10},
                       accept="application/vnd.github+json")
    if not isinstance(data, list):
        return []
    out = []
    for c in data:
        if c.get("type") == "User" and not c["login"].endswith("[bot]") and "bot" not in c["login"].lower():
            out.append(c["login"])
        if len(out) >= n:
            break
    return out


def enrich(rec: dict, log: RawLog) -> dict:
    """Owner profile, top contributors' profiles, README."""
    owner = fetch_user(rec["owner"])
    if owner:
        log.write("github_people", owner)
    people = []
    logins = fetch_contributors(rec["full_name"])
    if rec["owner_type"] == "User" and rec["owner"] not in logins:
        logins = [rec["owner"]] + logins
    for login in logins[:3]:
        p = owner if (owner and login == owner["login"]) else fetch_user(login)
        if p:
            people.append(p)
            if p is not owner:
                log.write("github_people", p)
    readme, readme_url, fetched_at = fetch_readme(rec["full_name"])
    rec["owner_profile"] = owner
    rec["people"] = people
    rec["readme"] = readme
    rec["readme_url"] = readme_url
    rec["readme_fetched_at"] = fetched_at
    return rec
