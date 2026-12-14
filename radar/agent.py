"""The analyst pass. The model reads only what the collectors fetched, writes short claims,
and must attach a verbatim quote plus a source id to every one. The evidence gate then
throws out any claim whose quote is not literally in the cited source.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import anthropic

from radar.config import AREAS, CACHE_DIR, COST_CAP_USD, FALLBACK_MODEL, MODEL, PRICES
from radar.evidence import Source, check_quote, find_quote, gate

FIELDS = ["what", "why_now", "founder", "open_question"]

SYSTEM = """You are an analyst at a pre-seed and seed venture fund. The fund backs technical founders at \
formation in AI, robotics, defense, energy, semiconductors, manufacturing and frontier infrastructure.

You get a bundle of sources fetched about one team: README text, repo metadata, Hacker News posts, \
paper abstracts, GitHub bios, a homepage, hiring posts. Each source has an id like S1.

Write claims for four fields:
- what: one claim, one plain sentence on what they build. Concrete nouns, no hype.
- why_now: one or two claims on why this matters now or how it fits the thesis.
- founder: zero to two claims about the people (background, prior work, credentials). Only if a source says it.
- open_question: one claim, phrased as the single diligence question you would ask first.

Rules:
- Every claim needs a quote copied character for character from ONE source, and that source's id. \
Copy a contiguous span of 6 to 30 words. Do not stitch spans, fix typos, or paraphrase inside the quote.
- The quote alone must support the whole claim. One fact per claim: if two facts need two quotes, \
write two claims.
- Use only the sources. If the sources do not support a field, omit claims for it.
- Write like a person: short, specific, no adjectives like "innovative", "cutting-edge", "revolutionary", \
"game-changing". No em dashes. No marketing voice.
- fits_thesis is false for consumer apps, prompt packs, tutorials, coding-agent plugins, hobby gadgets, \
research code with no team behind it, or anything outside the thesis. Tools for building hardware \
(CAD, PCB and chip design, RF, robot software, simulation) do fit when a team or company could be behind them.
- is_company is true if the sources show a company or a team forming one (product site, launch, hiring, \
org with a domain), false for a solo hobby or academic artifact.
- stage is one label for where the team is, judged only from the sources:
  forming: founders building a company now, pre-seed or seed (a launch, a YC batch, a waitlist, \
first customers or pilots, a small founding team, a seed round at most).
  later_stage: raised a Series A or later, or more than about $15M, or an established company \
(founded years ago, many employees, a product sold widely). Employees of a known company releasing \
its code also count.
  side_project: one person's project, student or hobby work, no company named or being formed.
  research: a lab, university or paper code release with no company behind it.
  unclear: the sources do not say.
  Give stage_quote, a verbatim span of 6 to 30 words from one source that shows the stage, and its \
stage_source_id. For unclear, leave both empty. A label without a quote is ignored."""

SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "area": {"type": "string", "enum": list(AREAS) + ["Other"]},
        "fits_thesis": {"type": "boolean"},
        "is_company": {"type": "boolean"},
        "stage": {"type": "string", "enum": ["forming", "later_stage", "side_project", "research", "unclear"]},
        "stage_quote": {"type": "string"},
        "stage_source_id": {"type": "string"},
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "field": {"type": "string", "enum": FIELDS},
                    "text": {"type": "string"},
                    "quote": {"type": "string"},
                    "source_id": {"type": "string"},
                },
                "required": ["field", "text", "quote", "source_id"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["name", "area", "fits_thesis", "is_company", "stage", "stage_quote", "stage_source_id", "claims"],
    "additionalProperties": False,
}


class Budget:
    def __init__(self, cap: float):
        self.cap = cap
        self.lock = threading.Lock()
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost = 0.0
        self.calls = 0
        self.cached = 0
        self.models: dict[str, int] = {}

    def add(self, model: str, usage) -> None:
        pin, pout = PRICES.get(model, PRICES[FALLBACK_MODEL])
        cin = (usage.input_tokens or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
        cread = getattr(usage, "cache_read_input_tokens", 0) or 0
        with self.lock:
            self.calls += 1
            self.models[model] = self.models.get(model, 0) + 1
            self.input_tokens += cin + cread
            self.output_tokens += usage.output_tokens or 0
            self.cost += cin * pin / 1e6 + cread * pin * 0.1 / 1e6 + (usage.output_tokens or 0) * pout / 1e6

    def exhausted(self) -> bool:
        with self.lock:
            return self.cost >= self.cap


def build_prompt(entity: dict, sources: dict[str, Source]) -> str:
    parts = [f"Team candidate: {entity['name']}", ""]
    for s in sources.values():
        parts.append(f"<source id=\"{s.id}\" kind=\"{s.kind}\" url=\"{s.url}\">\n{s.text}\n</source>")
    parts.append("\nReturn the JSON object.")
    return "\n\n".join(parts)


def _call(client: anthropic.Anthropic, model: str, prompt: str):
    return client.messages.create(
        model=model,
        max_tokens=4000,
        system=SYSTEM,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": prompt}],
    )


def name_tokens(name: str, entity: dict) -> set[str]:
    """The team's own name may appear in a claim without being quoted."""
    toks = set()
    for n in {name, entity.get("name", "")}:
        toks |= {w.lower() for w in re.findall(r"[A-Za-z0-9&.+-]+", n or "")}
    return toks


AGENT_CACHE = CACHE_DIR / "agent"


def _cache_key(model: str, prompt: str) -> str:
    """Same model, instructions, schema and sources give the same answer: reuse it, unbilled."""
    blob = json.dumps([model, SYSTEM, SCHEMA, prompt], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:40]


def _cached(model: str, prompt: str) -> str | None:
    p = AGENT_CACHE / _cache_key(model, prompt)
    return p.read_text() if p.exists() else None


def _store(model: str, prompt: str, text: str) -> None:
    AGENT_CACHE.mkdir(parents=True, exist_ok=True)
    tmp = AGENT_CACHE / f".{_cache_key(model, prompt)}.tmp"
    tmp.write_text(text)
    tmp.replace(AGENT_CACHE / _cache_key(model, prompt))


def check_stage(out: dict, sources: dict[str, Source]) -> dict:
    """The stage label counts only if its quote is verbatim in the source it cites."""
    label = out.get("stage") or "unclear"
    sid, quote = out.get("stage_source_id") or "", out.get("stage_quote") or ""
    if label == "unclear":
        return {"label": label, "verified": False, "reason": "no stage given"}
    why = check_quote(quote, sources.get(sid))
    if why:
        return {"label": label, "quote": quote, "source_id": sid, "verified": False, "reason": why}
    src = sources[sid]
    return {"label": label, "quote": find_quote(quote, src.text) or quote, "source_id": sid,
            "source_url": src.url, "source_kind": src.kind, "verified": True}


def analyze(client: anthropic.Anthropic, entity: dict, sources: dict[str, Source], budget: Budget) -> dict:
    prompt = build_prompt(entity, sources)
    model, cached = MODEL, False
    text = _cached(model, prompt)
    if text is not None:
        cached = True
        with budget.lock:
            budget.cached += 1
    else:
        if budget.exhausted():
            return {"error": "cost cap reached, skipped"}
        try:
            resp = _call(client, model, prompt)
        except (anthropic.NotFoundError, anthropic.BadRequestError):
            model = FALLBACK_MODEL
            resp = _call(client, model, prompt)
        budget.add(model, resp.usage)
        if resp.stop_reason == "refusal":
            return {"error": "model declined", "model": model}
        text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        out = json.loads(text)
    except json.JSONDecodeError:
        return {"error": "unparseable output", "model": model}
    if not cached and model == MODEL:
        _store(model, prompt, text)
    res = gate(out.get("claims", []), sources, name_tokens(out.get("name") or entity["name"], entity))
    return {
        "stage": check_stage(out, sources),
        "cached": cached,
        "model": model,
        "name": out.get("name") or entity["name"],
        "area": out.get("area"),
        "fits_thesis": bool(out.get("fits_thesis")),
        "is_company": bool(out.get("is_company")),
        "claims": res.kept,
        "dropped": res.dropped,
    }


def run_all(items: list[tuple[dict, dict[str, Source]]], api_key: str, workers: int = 6) -> tuple[list[dict], Budget]:
    client = anthropic.Anthropic(api_key=api_key, max_retries=4)
    budget = Budget(COST_CAP_USD)

    def one(pair):
        e, srcs = pair
        try:
            return analyze(client, e, srcs, budget)
        except anthropic.APIError as ex:
            return {"error": f"api error: {type(ex).__name__}"}

    with ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(one, items))
    return results, budget
