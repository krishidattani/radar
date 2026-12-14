"""Thesis, filters and paths. Everything the pipeline treats as policy lives here."""
from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Locally everything lives in the repo. In the service, RADAR_DATA points at a volume.
_DATA = os.environ.get("RADAR_DATA")
if _DATA:
    CACHE_DIR = Path(_DATA) / "cache"
    RAW_DIR = Path(_DATA) / "raw"
    STATE_FILE = Path(_DATA) / "state.json"
    OUT_DIR = Path(_DATA) / "site"
else:
    CACHE_DIR = ROOT / ".cache"
    RAW_DIR = ROOT / "data" / "raw"
    STATE_FILE = ROOT / "data" / "state.json"
    OUT_DIR = ROOT / "docs"
PUBLIC_URL = os.environ.get("RADAR_PUBLIC_URL", "https://radar.achalalabs.com").rstrip("/")

LOOKBACK_DAYS = 90
HN_LOOKBACK_DAYS = 45
ARXIV_MAX = 400
TOP_N_AGENT = 25

MODEL = os.environ.get("RADAR_MODEL", "claude-sonnet-5-5")
FALLBACK_MODEL = "claude-opus-5-5"
# USD per million tokens (input, output)
PRICES = {"claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0)}
COST_CAP_USD = float(os.environ.get("RADAR_COST_CAP", "5.0"))

# Thesis areas. Each area: GitHub topics to search, and keywords used to classify
# any record (repo, paper, post) into the area.
AREAS: dict[str, dict] = {
    "Robotics": {
        "topics": ["robotics", "ros2", "humanoid", "embodied-ai", "robot-learning",
                   "manipulation", "legged-robots", "teleoperation", "lerobot", "mujoco", "isaac-lab"],
        "keywords": ["robot", "robotic", "ros2", "ros 2", "humanoid", "manipulat", "embodied",
                     "teleoperat", "gripper", "actuator", "legged", "quadruped", "vla ",
                     "vision-language-action", "sim2real", "sim-to-real", "dexterous"],
    },
    "Autonomy and defense": {
        "topics": ["drone", "uav", "autonomous-vehicles", "px4", "ardupilot", "defense",
                   "counter-uas", "satellite", "aerospace", "slam", "sdr", "rocketry", "cubesat"],
        "keywords": ["drone", "uav", "uas", "autonomous vehicle", "autonomous driving", "autonomous flight", "autonomous system", "self-driving", "px4", "ardupilot", "defense", "defence",
                     "military", "missile", "radar", "sonar", "satellite", "spacecraft", "rocket",
                     "aerospace", "avionics", "lidar", "slam", "navigation", "gnss", "electronic warfare"],
    },
    "Energy": {
        "topics": ["energy", "battery", "power-grid", "smart-grid", "solar", "fusion",
                   "power-systems", "ev-charging", "nuclear"],
        "keywords": ["battery", "batteries", "grid", "solar", "fusion", "nuclear", "reactor",
                     "power system", "energy storage", "inverter", "electrolyz", "hydrogen",
                     "photovoltaic", "transmission line", "plasma", "tokamak", "geothermal"],
    },
    "Semiconductors": {
        "topics": ["fpga", "verilog", "systemverilog", "rtl", "eda", "chip-design", "risc-v",
                   "asic", "hardware-design", "semiconductor", "kicad", "photonics", "quantum-computing"],
        "keywords": ["fpga", "verilog", "rtl", "asic", "risc-v", "riscv", "eda ", "chip design",
                     "silicon", "semiconductor", "tapeout", "tape-out", "lithograph", "wafer",
                     "photonic", "systemverilog", "hls", "netlist", "place and route", "quantum comput",
                     "qubit", "kicad", "pcb"],
    },
    "Manufacturing": {
        "topics": ["manufacturing", "cad", "cnc", "3d-printing", "industrial-automation",
                   "plc", "digital-twin", "machining"],
        "keywords": ["manufactur", "cad", "cnc", "3d print", "additive", "machining", "plc",
                     "factory", "industrial", "digital twin", "pcb", "firmware", "mechanical design",
                     "injection mold", "supply chain"],
    },
    "AI infrastructure": {
        "topics": ["llm-inference", "inference-engine", "cuda", "gpu-kernels", "triton",
                   "model-serving", "distributed-training", "compiler", "quantization"],
        "keywords": ["inference", "cuda", "gpu", "kernel", "triton", "serving", "quantiz",
                     "distributed training", "compiler", "tpu", "accelerator", "throughput",
                     "kv cache", "kv-cache", "speculative decoding", "attention kernel", "mlir"],
    },
    "AI agents and models": {
        # Generic agent topics are left out on purpose: they are flooded with prompt packs.
        "topics": ["foundation-models", "world-model", "world-models", "reinforcement-learning",
                   "vision-language-action"],
        "keywords": ["world model", "foundation model", "reinforcement learning", "agentic",
                     "pretrain", "post-train", "reasoning model", "multimodal"],
    },
}

# Orgs whose repos are not formation-stage companies.
BIG_ORGS = {
    "google", "google-deepmind", "google-research", "googlecloudplatform", "microsoft", "azure",
    "nvidia", "nvidia-isaac-ros", "nvlabs", "meta", "facebookresearch", "facebook", "meta-llama",
    "pytorch", "openai", "anthropics", "apple", "amazon", "aws", "awslabs", "aws-samples",
    "alibaba", "qwenlm", "alibaba-damo-academy", "bytedance", "bytedance-seed", "tencent",
    "tencent-hunyuan", "baidu", "paddlepaddle", "huggingface", "intel", "amd", "rocm", "ibm",
    "salesforce", "oracle", "netflix", "uber", "linkedin", "x-ai", "xai-org", "mistralai",
    "deepseek-ai", "moonshotai", "zai-org", "thudm", "openbmb", "internlm", "opengvlab",
    "shanghai-ai-lab", "ros2", "ros", "ros-planning", "ros-controls", "px4", "ardupilot",
    "tesla", "spacex", "samsung", "sony", "huawei", "xiaomi", "xiaomimimo", "unitreerobotics",
    "vercel", "cloudflare", "github", "stanford", "mit", "berkeley", "cmu", "tsinghua",
    "allenai", "eth-zurich", "langchain-ai", "run-llama", "vllm-project", "sgl-project",
    "tencentarc", "scaleapi", "black-forest-labs", "showlab", "openmoss", "leggedrobotics",
    "worldbench", "nvidia-cosmos", "physical-intelligence", "huggingface-robotics", "lerobot",
    "ggml-org", "ollama", "lmstudio-ai", "modelcontextprotocol", "nousresearch",
}

JUNK_NAME = re.compile(
    r"awesome|tutorial|course|curriculum|roadmap|interview|leetcode|homework|lecture|"
    r"cheatsheet|cheat-sheet|notes|study|learning-path|bootcamp|book|papers?-list|reading-list|"
    r"resources|collection|prompts?$|dotfiles|template|boilerplate|starter|examples?$|demo$|"
    r"skills?$|system-prompts|cursor-rules|claude-code|codex-|-codex|jailbreak|free-|crack",
    re.I,
)
JUNK_DESC = re.compile(
    r"\bawesome\b|curated list|a list of|collection of|tutorial|course|lecture|study notes|"
    r"for beginners|learn how to|homework|my solutions|cheat ?sheet|interview|leaked|"
    r"system prompts|prompt collection|unofficial mirror|reading list|paper list|survey of|"
    r"claude.code|claude skill|codex|cursor|gemini cli|agent skill|skills? for|mcp server|"
    r"home assistant|minecraft|discord bot|telegram bot",
    re.I,
)

# Domains that are hosts, not companies.
GENERIC_DOMAINS = {
    "github.com", "gitlab.com", "arxiv.org", "youtube.com", "youtu.be", "medium.com",
    "substack.com", "x.com", "twitter.com", "huggingface.co", "google.com", "docs.google.com",
    "notion.site", "notion.so", "linkedin.com", "reddit.com", "news.ycombinator.com",
    "vercel.app", "netlify.app", "pages.dev", "readthedocs.io", "readthedocs.org", "gitbook.io",
    "discord.gg", "discord.com", "apps.apple.com", "play.google.com", "producthunt.com",
    "wikipedia.org", "openreview.net", "paperswithcode.com", "colab.research.google.com",
    "drive.google.com", "bit.ly", "t.co", "pypi.org", "npmjs.com", "crates.io", "hf.co",
    "zenodo.org", "doi.org", "sites.google.com", "itch.io", "kickstarter.com", "crowdsupply.com",
    "hackaday.io", "bsky.app", "railway.app", "fly.dev", "herokuapp.com", "streamlit.app",
}

FOUNDER_PATTERNS: list[tuple[str, re.Pattern, int]] = [
    ("PhD", re.compile(r"\bph\.?d\b|\bdoctoral\b|\bdphil\b", re.I), 5),
    ("founder", re.compile(r"\b(co-?)?founder\b|\bceo\b|\bcto\b|\bfounding\b", re.I), 6),
    ("ex-frontier lab", re.compile(
        r"\b(ex-?|former(ly)?\s+(at\s+)?|prev(iously)?\s+(at\s+)?|@)\s*(openai|deepmind|google brain|"
        r"anthropic|meta ai|fair|nvidia|tesla|spacex|anduril|boston dynamics|waymo|cruise|"
        r"apple|figure|skydio|shield ai|palantir|jane street|citadel|intel|amd|tsmc|apple)", re.I), 6),
    ("top lab or school", re.compile(
        r"\b(mit|stanford|cmu|carnegie mellon|berkeley|eth zurich|eth z|caltech|oxford|cambridge|"
        r"princeton|harvard|georgia tech|tsinghua|epfl|max planck|jpl|darpa|lincoln lab)\b", re.I), 3),
    ("research", re.compile(r"\bresearch(er| scientist| engineer)\b|\bprofessor\b|\bpostdoc\b", re.I), 2),
    ("YC", re.compile(r"\by ?combinator\b|\byc ?[swfx]\d{2}\b|\(yc [swfx]\d{2}\)", re.I), 5),
]


def load_anthropic_key() -> str | None:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"]
    for p in [ROOT / ".env", Path.home() / "knowfeed/.env", Path.home() / "build_diligence_os/.env"]:
        if p.exists():
            for line in p.read_text().splitlines():
                if line.strip().startswith("ANTHROPIC_API_KEY="):
                    v = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if v:
                        return v
    return None


_KW_CACHE: dict[str, re.Pattern] = {}


def _kw(k: str) -> re.Pattern:
    if k not in _KW_CACHE:
        _KW_CACHE[k] = re.compile(r"(?<![a-z0-9])" + re.escape(k))
    return _KW_CACHE[k]


def classify(text: str) -> dict[str, int]:
    """Count thesis keyword hits per area in a blob of text."""
    t = " " + text.lower() + " "
    out = {}
    for area, spec in AREAS.items():
        n = sum(1 for k in spec["keywords"] if _kw(k).search(t))
        if n:
            out[area] = n
    return out
