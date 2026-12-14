"""The evidence gate.

The model never gets the last word. Every claim it makes has to carry a verbatim quote
and the id of the source it came from. This module checks that the quote is literally
present in that source's fetched text. A claim that fails is dropped and counted.
"""
from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field

MIN_QUOTE_WORDS = 4
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")

_TRANS = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-",
    "\u00a0": " ", "\u2026": "...", "\u2010": "-", "\u2011": "-", "\u2212": "-", "\u00d7": "x",
    "\u2032": "'", "\u2033": '"', "\u00ad": None, "\u200b": None, "\u200c": None, "\u200d": None,
    "\ufeff": None,
})


def normalize(s: str) -> str:
    """Whitespace and typographic normalization only (NFKC folds ligatures and full-width
    forms; curly quotes, dashes and the multiplication sign map to ASCII). Case and wording
    are preserved."""
    return " ".join(unicodedata.normalize("NFKC", s or "").translate(_TRANS).split())


# Characters that may differ between a faithful copy and the page without changing what it
# says: spaces, hyphens, underscores, quote marks, asterisks, and periods or commas that are
# not part of a number ("Ph.D." vs "PhD", "ESP-32" vs "ESP32", "$2,000" vs "$2000").
# Letters and digits are never skipped, so "2.0T" stays distinct from "20T" and "ESP32"
# from "ESP8266".
_SKIP = set(" -_'\"*`\\")


def _loose(t: str, lower: bool = False, keep_space: bool = False) -> tuple[str, list[int]]:
    """t with separator punctuation removed, plus each kept character's index in t."""
    out, idx = [], []
    n = len(t)
    for i, c in enumerate(t):
        prev_d = i > 0 and t[i - 1].isdigit()
        next_d = i + 1 < n and t[i + 1].isdigit()
        if c == " " and keep_space:
            pass
        elif c in _SKIP:
            continue
        elif c == "." and not (prev_d and next_d):
            continue
        elif c == "," and not (prev_d and next_d and re.match(r"\d{1,2}(?!\d)", t[i + 1:])):
            continue  # "2,000" drops the comma; "1,5" keeps it, it is a decimal
        out.append(c.lower() if lower else c)
        idx.append(i)
    return "".join(out), idx


def find_quote(quote: str, text: str) -> str | None:
    """The exact span of the normalized source that the quote matches, or None. A quote
    that differs from the page only in separator punctuation is matched, and the page's own
    wording is returned, so what is shown is always a literal substring of the source."""
    q, t = normalize(quote).strip(" .\"'"), normalize(text)
    if q in t:
        return q
    lq, _ = _loose(q)
    lt, idx = _loose(t)
    if not lq:
        return None
    at = lt.find(lq)
    if at < 0:
        return None
    return t[idx[at]: idx[at + len(lq) - 1] + 1]


def clean_markdown(md: str, limit: int = 9000) -> str:
    """Turn a README into plain readable text. The model sees, and is verified against,
    exactly this text."""
    s = md
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.S)
    s = re.sub(r"```.*?```", " ", s, flags=re.S)           # code blocks
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", s)              # images
    s = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", " ", s)  # badges
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)           # links -> text
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</p>|</div>|</h\d>|</li>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)                           # html tags
    s = html.unescape(s)
    s = re.sub(r"^\s{0,3}#{1,6}\s*", "", s, flags=re.M)      # headings
    s = re.sub(r"^[ \t]*(?:>[ \t]?)+", "", s, flags=re.M)     # blockquote markers
    s = re.sub(r"\\([\\`*_{}\[\]()#+\-.!>|])", r"\1", s)     # markdown escapes
    s = re.sub(r"(\*\*|__|`)", "", s)                        # emphasis, inline code
    s = re.sub(r"^\s*[-*+]\s+", "- ", s, flags=re.M)
    s = re.sub(r"^\s*\|?[-:| ]{3,}\|?\s*$", "", s, flags=re.M)  # table rules
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s[:limit]


def clean_html_page(page: str, limit: int = 6000) -> str:
    s = re.sub(r"<(script|style|noscript|svg|nav|footer)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
    title = re.search(r"<title[^>]*>(.*?)</title>", page, flags=re.S | re.I)
    meta = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)', page, flags=re.I)
    s = re.sub(r"<br\s*/?>|</p>|</div>|</h\d>|</li>|</section>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    lines = [" ".join(l.split()) for l in s.splitlines()]
    body = "\n".join(l for l in lines if len(l) > 2)
    head = ""
    if title:
        head += html.unescape(" ".join(title.group(1).split())) + "\n"
    if meta:
        head += html.unescape(meta.group(1)) + "\n"
    return (head + body)[:limit]


@dataclass
class Source:
    id: str
    kind: str
    url: str
    text: str
    fetched_at: str
    label: str = ""


@dataclass
class GateResult:
    kept: list[dict] = field(default_factory=list)
    dropped: list[dict] = field(default_factory=list)


def check_quote(quote: str, source: Source | None) -> str | None:
    """Returns None if the quote passes, else the reason it fails."""
    if source is None:
        return "unknown source id"
    q = normalize(quote).strip(" .\"'")
    cjk = len(_CJK.findall(q))
    words = len(q.split()) + cjk // 2  # Chinese/Japanese text has no spaces; two characters ~ one word
    if words < MIN_QUOTE_WORDS:
        return f"quote shorter than {MIN_QUOTE_WORDS} words"
    if find_quote(q, source.text) is None:
        return "quote not found in cited source"
    return None


# Words that can open or fill a sentence without being a specific fact.
_COMMON = set("""they the a an it its their this that these those one two other founders founder team company
he she we our who which and or but so as at in on of for to from with by into over under about after before
open source ai api apis sdk gpu gpus cpu llm llms ml rl ui us usa yc hn mcp pdf""".split())
_NUM = re.compile(r"\$?\d[\d,.]*(?:x\d[\d,.]*)*[kKmMbB%x]?")  # 4x2 is one token
_PROPER = re.compile(r"\b[A-Z][A-Za-z0-9&.+-]*[A-Za-z0-9]")


def specifics(text: str) -> set[str]:
    """Names and numbers in a claim: the parts a reader would take as fact."""
    t = normalize(text)
    out = {m.group(0).rstrip(".,").lower() for m in _NUM.finditer(t)}
    for m in _PROPER.finditer(t):
        w = m.group(0).rstrip(".").lower()
        start = m.start() == 0 or t[:m.start()].rstrip().endswith((".", ":", ";", "!", "?"))
        if start and m.group(0)[1:].islower():
            continue  # an ordinary word capitalized only because it opens a sentence
        if w not in _COMMON:
            out.add(w)
    return {w for w in out if w}


def check_support(text: str, quote: str, allow: set[str] = frozenset(), source_text: str = "") -> str | None:
    """Every name and number in the claim must appear in its quote or in the source it
    cites (or be the team's own name). A claim that brings in a fact from nowhere, such
    as an employer the source never mentions, is rejected."""
    q = normalize(quote).lower()
    full = normalize(source_text).lower()
    loose_words = _loose(f"{q} {full}", lower=True, keep_space=True)[0]
    loose_joined = loose_words.replace(" ", "")
    loose_allow = {_loose(a, lower=True)[0] for a in allow}

    def present(w: str) -> bool:
        if w in q or w in full or w in allow:
            return True
        lw = _loose(w, lower=True)[0]
        if not lw:
            return True
        if lw in loose_allow:
            return True
        # Same characters, different separators inside one token ("Ph.D.", "ESP-32", "4x2").
        if any(lw in tok for tok in loose_words.split()):
            return True
        # A compound written with a hyphen or dot may be spaced in the source ("AI-driven"
        # vs "AI driven"). Only compounds get this, so a lone number cannot be assembled
        # from digits in neighbouring words.
        return bool(re.search(r"[A-Za-z0-9][-./][A-Za-z0-9]", w)) and lw in loose_joined

    missing = sorted(w for w in specifics(text) if not present(w))
    return f"not in cited source: {', '.join(missing)}" if missing else None


def _src_tokens(src: Source | None) -> set[str]:
    """The cited repo or page name (e.g. github.com/org/hflow) may name the product."""
    if src is None:
        return set()
    return {w.lower() for w in re.findall(r"[A-Za-z0-9]+", f"{src.url} {src.label}")}


def gate(claims: list[dict], sources: dict[str, Source], allow: set[str] = frozenset()) -> GateResult:
    """claims: [{field, text, quote, source_id}]. Keeps only claims whose quote is verbatim
    in the source they cite. A real quote attributed to the wrong source is rejected."""
    res = GateResult()
    for c in claims:
        src = sources.get(c.get("source_id", ""))
        why = check_quote(c.get("quote", ""), src) or check_support(c.get("text", ""), c.get("quote", ""), allow | _src_tokens(src), src.text if src else "")
        if why:
            res.dropped.append({**c, "reason": why})
        else:
            # Publish the source's own wording, which may differ from the model's copy only
            # in separator punctuation.
            exact = find_quote(c["quote"], src.text) or normalize(c["quote"])
            res.kept.append({**c, "quote": exact, "source_url": src.url, "source_kind": src.kind,
                             "source_label": src.label, "fetched_at": src.fetched_at})
    return res
