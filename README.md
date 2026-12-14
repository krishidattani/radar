# Radar

Radar by Achala Labs finds technical teams at formation before everyone else does. It watches GitHub, Hacker News, arXiv and hiring posts, joins the signals into teams, ranks them with plain arithmetic, and then lets a model write about each team only where it can quote a fetched source word for word.

Thesis: AI, robotics, defense, energy, semiconductors, manufacturing and frontier infrastructure. Pre-seed and seed.

Run it to build your own board; scraped data is not included in this repo.

## How it works

```
collectors -> entity resolution -> deterministic score -> evidence-gated agent -> board, JSON, MCP
```

1. **Collect.** `radar/collectors/`
   - GitHub: repos created in the last 90 days under about 60 thesis topics (ros2, humanoid, drone, px4, battery, fusion, fpga, verilog, risc-v, kicad, cad, cnc, llm-inference, cuda and so on), sorted by stars. Star velocity is stars per day since creation. Forks, archived repos, awesome-lists, courses, tutorials, prompt packs, coding-agent plugins, big-company orgs, and repos whose forks are under 1% of stars (a common sign of bought stars) are dropped and counted.
   - Hacker News (Algolia): Show HN and Launch HN posts from the last 45 days with a thesis keyword in the title, plus every top-level post in the current "Who is hiring" thread.
   - arXiv: the newest cs.RO, cs.AR, eess.SY and cs.LG papers that link to code or a project page (eess.SY and cs.LG filtered to thesis keywords).
   - Links out of HN posts and papers into GitHub are followed, so a paper or a launch can corroborate a repo.
   - Every raw record is written to `data/raw/<run>/<source>.jsonl` with its source URL and fetch time.
2. **Resolve.** `radar/resolve.py` Records become teams through shared keys: `gh:<owner>` for a GitHub user or org, `dom:<domain>` for a website. A repo links its owner to its homepage, an org links to its blog, a launch post links to the site and repo in its body, a paper links to the repos in its abstract. Union-find joins everything connected. Hiring posts attach to teams that already exist.
3. **Score.** `radar/score.py` Six capped components, 100 points total, plus one stage adjustment that can only subtract. Traction (40): the stronger of GitHub star velocity (log scale, 100 stars a day is full) and an HN launch (points plus comments, square-root scale, 300 is full) earns up to 30, the weaker adds up to 10, so a front-page Launch HN with no repo stands level with a fast repo. Recency (10). Founder signals in GitHub bios and launch titles such as PhD, founder title, ex-frontier lab, top school, YC (20). Independent source types (15). Formation signs such as an org account, a young org, an own domain, a company launch, a hiring post (10). Thesis fit (5). Stage (0 to -30): a funding round named in a fetched page (-25), an org account older than 2.5 years (-15), a personal repo with no org, domain, launch or hiring post (-8), or the model's stage label (later stage -25, side project -15, research release -12), which counts only when its quote passes the evidence gate. The strongest single stage flag applies. Every component carries a one-line reason. At most 9 teams per area go to the model, so one hot category cannot crowd out the thesis. After the model pass the board is rescored with the same formula, since verified stage labels now exist.
4. **Verify.** `radar/agent.py`, `radar/evidence.py` The model (low effort, JSON schema output) reads only the bundle of sources fetched for one team: README, repo metadata, org and contributor bios, HN posts, paper abstracts, homepage text, hiring post. Each source gets an id. It writes claims for four fields (what they build, why now, founder, the first diligence question) and every claim must carry a verbatim quote and the id of the source it came from. It also gives one stage label (forming, later stage, side project, research, unclear) with its own quote. Code then checks that each quote is inside its cited source and at least four words long, and that every name and number in the claim appears in that source. Matching forgives typography and separators only: curly quotes, dashes, ligatures, full-width forms, "4×2" against "4x2", "Ph.D." against "PhD", "ESP-32" against "ESP32", "$2,000" against "$2000". Letters and digits are never skipped, so "2.0T" does not match "20T" and "ESP8266" does not match "ESP32", and the quote published on the board is the source's own wording, not the model's copy. Claims that fail are discarded, counted, and listed on the card with the reason. A real quote attributed to the wrong source fails. The model also marks a team as off-thesis; those are listed under "Set aside", not hidden. Answers are cached by a hash of the model, instructions, schema and source bundle, so a team whose sources did not change is not billed again. Spend is tracked from token usage and the run stops calling the model at the cap ($5 by default).
5. **Publish.** `radar/site.py` writes `index.html` (data inlined, no fetch, no layout shift) and `data.json`. `radar/server.py` serves both plus the MCP endpoint.

## Run it

```
python3.13 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m radar run            # full pipeline, about a minute with a warm cache
.venv/bin/python -m radar run --no-agent # scores and links only, no model spend
.venv/bin/python -m radar serve          # board at :8000/, data at /data.json, MCP at /mcp, /healthz
.venv/bin/python -m pytest -q tests
```

Credentials: `GITHUB_TOKEN` (falls back to `gh auth token`) and `ANTHROPIC_API_KEY` (falls back to a local `.env`). Neither is ever written to the repo.

Settings by environment: `RADAR_DATA` (a volume path; cache, raw records, state and the built site go there), `RADAR_PUBLIC_URL`, `RADAR_COST_CAP`, `RADAR_MODEL`, `RADAR_REFRESH=0` to turn off the daily refresh, `PORT`.

## MCP

Public, read only, no key, 60 requests a minute per IP.

```
# add to any MCP client as an HTTP server
https://<your-deployment>/mcp
```

Tools: `latest_companies(thesis_area?, limit?)`, `search_companies(query)`, `get_company(id)` (every verified claim with its quote and source URL, plus the discard count), `run_stats()`. `scripts/mcp_smoke.py <url>` runs a real client handshake against any deployment.

## Deploy

`railway up` builds the Dockerfile. Attach a volume at `/data`. On first boot the service copies the last local run (baked into the image) into the volume, so the board is never empty. A background loop reruns the pipeline when the data is older than 24 hours, one run at a time, under the spend cap; it stays off until `GITHUB_TOKEN` is set, and a failed run keeps serving the last good board. `.github/workflows/daily.yml` does the same on a schedule if the repo lives on GitHub instead.

## Design decisions

**The rank is arithmetic, not a model.** A partner should be able to ask why a team is fifth and get an answer that does not change when asked twice. Each component is capped and printed with its reason, the inputs are saved raw, and the same inputs give the same order. Models are good at reading and bad at being consistent judges of "promising", so they are kept out of the ordering.

**The model writes, the code decides what survives.** The failure that makes AI research tools unusable for diligence is the fluent sentence nobody can trace. Here a claim exists only if its quote is found in the exact source it cites. That gate is cheap, deterministic and easy to test (`tests/test_evidence.py`): fabricated quotes, paraphrases, quotes from a different source, unknown source ids and fragments too short to mean anything are all rejected. Discards are shown, not hidden, because the discard rate is the honest measure of how much to trust the rest.

**Limits worth knowing.** The gate proves the quote exists, not that the claim follows from it. The prompt asks for one fact per claim with a quote that supports the whole claim, and the quote sits under every claim so a reader can check in a second, but entailment is not machine-checked. GitHub stars can be gamed; the fork ratio filter catches the crude cases only. Founder signals come from what people write in their own bios. Stage is read from public pages, so a team that raised quietly and says nothing about it is not marked down, and the model's off-thesis call is a judgment that can differ between runs for borderline teams (it is listed, not hidden, for that reason).
