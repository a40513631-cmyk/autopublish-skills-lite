# AutoPublish Lite — AI Blog QA Gate (Free)

**9 automatic checks for an AI-written blog post before it goes live — 0 model calls, standard-library Python.**

A small, deterministic QA gate that reads your Markdown draft and returns `PASS` or `FAIL` with the exact line of every problem. This is **AutoPublish Lite — AI Blog QA Gate (Free)**, the free Lite edition (v1.1.1, MIT licensed) of **AutoPublish — AI Blog QA & Auto-Publisher** (the full kit adds publishers, URL live checks and five more skills).

Python 3.10+ · standard library only (PyYAML optional) · macOS, Linux, Windows

## Demo (Full Kit, 30 s)

![Full Kit demo — 30-second local run](assets/demo_30s.gif)

*This is the **Full Kit** demo, not the free Lite kit: bad draft FAIL → good draft PASS → WordPress draft publish + image upload (local mock server) → Post-Publish Live Check → LIVE OK. Each screen is a formatted summary of the real local CLI JSON; no live website was called. The free Lite kit in this repository covers the QA gate and the local-file check only.*

## Try it in 2 minutes (copy and paste)

Clone this repo, open a terminal in the folder, and paste the block for your computer. Nothing is installed and nothing is published.

```bash
git clone https://github.com/a40513631-cmyk/autopublish-skills-lite.git
cd autopublish-skills-lite
```

**macOS / Linux (Terminal — bash or zsh)**

```bash
python3 --version                                           # expect 3.10 or newer
python3 pipeline/qa_gate.py samples/draft.sample.md         # -> STATUS: PASS
python3 pipeline/qa_gate.py samples/draft_bad.sample.md     # -> STATUS: FAIL (on purpose)
python3 pipeline/live_check.py --file samples/draft.sample.md   # -> Badge : LOCAL FILE
```

**Windows (PowerShell)** — type `python` instead of `python3`:

```powershell
python --version
python pipeline\qa_gate.py samples\draft.sample.md
python pipeline\qa_gate.py samples\draft_bad.sample.md
python pipeline\live_check.py --file samples\draft.sample.md
```

What success looks like:

- The first `qa_gate.py` prints `STATUS: PASS   (9 checks, 0 error(s), 0 warning(s))`.
- The second prints `STATUS: FAIL` and lists the mistakes it caught — that is the gate doing its job.
- `live_check.py --file ...` ends with `Badge : LOCAL FILE` and writes `live-check-<slug>-<time>.json`, `.md` and `.html` under `out/live_check/`.

More ways to read the same result:

```bash
python3 pipeline/qa_gate.py samples/draft.sample.md --json
python3 pipeline/qa_gate.py samples/draft.sample.md --report out/qa.json
python3 pipeline/qa_gate.py samples/draft.sample.md --strict   # warnings count as failures too
```

No config file is needed — the defaults are built in. If you have a `config.yaml` with a `qa:` section (same keys as the full kit), pass it with `--config config.yaml`.

## What's in the free Lite kit

| Included in Lite | What it does |
|---|---|
| `pipeline/qa_gate.py` + `pipeline/kitlib.py` | The editorial QA gate: 9 deterministic checks, human report or JSON, exit code 0 (PASS) / 1 (FAIL) / 2 (usage) |
| `pipeline/live_check.py` | Local Post-Publish Live Check (local files only — no network code): title present, local images intact, local links intact, SHA-256, QA summary; writes JSON + one-page Markdown/HTML report |
| `skills/draft-writer/SKILL.md` | One writing skill (SKILL.md, compatible with Claude Code) that drafts a long-form Markdown article with YAML front matter from a short topic brief, following the gate's rules |
| `samples/draft.sample.md` | A complete sample post that passes the gate |
| `samples/draft_bad.sample.md` | A failing sample that shows every rule the gate catches |
| `samples/topic.sample.json` | An example topic brief you can copy |

## Free Lite vs. full Kit

| | AutoPublish Lite — AI Blog QA Gate (Free) (this repo, $0) | AutoPublish — AI Blog QA & Auto-Publisher — $19 Early Access |
|---|---|---|
| 9-check deterministic QA gate (offline, 0 model calls, line numbers, JSON report, exit 0/1/2) | Yes | Yes |
| Writing skills (`SKILL.md`) | 1 — `draft-writer` | 6 — `topic-radar`, `outline-builder`, `draft-writer`, `fact-check-gate`, `visual-qa-gate`, `publish-and-log` |
| Post-Publish Live Check | Local `.md` / `.html` files only (`--file`) | Local files **and** the real published URL: HTTP 200, title/H1 match, images that load, dead links → `LIVE OK` / `LIVE CHECK FAILED` report |
| Publishers | — | Markdown (Hugo / Astro / Jekyll), WordPress REST API (Application Password), Ghost Admin API (HS256 JWT); image upload + featured image; `--dry-run`; append-only `publish_log.jsonl` |
| Orchestrator & setup check | — | `run_pipeline.py` (topic JSON + draft → QA gate → publish → log → optional `--live-check`), `doctor.py` |
| Docs & prompts | README | 18-page Quick Start PDF, CMS setup guide, troubleshooting, FAQ, style-guide template, 30 editor prompts, scheduling examples |
| Tests | — | 160 unittest tests (Linux, Windows 11) |
| Price | $0 (MIT) | $19 one-time, 14-day refund |

## Links

- **AutoPublish Lite — AI Blog QA Gate (Free)** (Gumroad, $0+ — pay what you want, $0 is fine): https://2883596724609.gumroad.com/l/autopublish-skills-lite
- **AutoPublish — AI Blog QA & Auto-Publisher** (full kit — Gumroad, $19 Early Access): https://2883596724609.gumroad.com/l/autopublish-skills-kit
- **dev.to write-up:** [AutoPublish Lite: Free AI Blog QA Gate (9 Checks, No LLM Calls)](https://dev.to/velqora/a-deterministic-qa-gate-for-ai-written-blog-posts-free-lite-kit-9-checks-no-model-calls-l)

## What the QA gate checks

| Check | What it catches |
|---|---|
| `front_matter` | missing/empty required keys, bad slug, bad ISO date (including impossible dates like 2026-02-30), title > 70, description > 160 |
| `word_count` | drafts under 1200 words or over 4000 (configurable) |
| `headings` | H1 in body, too few/many H2s, level jumps (H2 → H4), duplicate or empty headings |
| `banned_phrases` | 22 built-in AI clichés ("delve into", "game-changer", "in conclusion", ...) |
| `placeholder_text` | "TODO", "TBD", "lorem ipsum", "[insert ..." |
| `duplicate_sentences` | any 40+ character sentence repeated in the draft |
| `links` | empty URLs, missing anchor text, unsafe schemes, placeholder hosts, `http://`, missing internal links |
| `images` | missing alt text, generic alt ("image", "photo"), empty src, `<img>` without `alt` |
| `numeric_claims` | percentages, prices, "N million", "Nx" without an inline source, or no `## Sources` section |

Exit codes: `0` PASS, `1` FAIL, `2` usage or input error. A `[front_matter]` date that does not exist on the calendar is reported as a normal FAIL, not a crash.

## Install the free skill in Claude Code

```bash
mkdir -p .claude/skills
cp -r skills/* .claude/skills/
```

On Windows PowerShell:

```powershell
New-Item -ItemType Directory -Force .claude\skills
Copy-Item -Recurse skills\* .claude\skills\
```

Then start Claude Code in this folder and type `/draft-writer`. The skill tells your AI assistant the required front matter, the body rules the gate enforces, the prohibited phrases and a self-check it runs before handing the draft back. Ask it to write a draft, then gate the result:

```bash
python3 pipeline/qa_gate.py drafts/<your-slug>.md      # on Windows: python pipeline\qa_gate.py ...
```

## Local Post-Publish Live Check (free edition)

```bash
python3 pipeline/live_check.py --file drafts/my-post.md
python3 pipeline/live_check.py --file page.html
```

It checks: the **title** (front matter `title` for Markdown, `<title>` / `<h1>` for HTML), **images** (every `![alt](src)` / `<img src>` — a missing local file is flagged; remote `https://` addresses are listed but never fetched), **links** (a missing local file is flagged; site-absolute and external links are listed but not fetched), the file's **SHA-256** fingerprint and the QA gate summary. Results: `Badge : LOCAL FILE` (exit 0) or `Badge : LIVE CHECK FAILED` (exit 1) with the exact problems, plus three report files (`.json`, `.md`, `.html`) and one line in `out/publish_log.jsonl` (`"action": "live_check"`).

This free edition reads local files only: it makes **no network request**, and its `live_check.py` contains no URL-checking or HTTP-fetch code. Running `--url` in Lite prints an upgrade message and exits with code 2. Options such as `--draft`, `--check-assets` and `--check-links` belong to the full kit.

## Honest limitations

- **Free Lite `live_check.py` is local-file only.** It has no network code and never opens a URL. URL mode, `--check-assets` and `--check-links` are part of the paid kit.
- **WordPress and Ghost publishers are live-instance beta.** In the full kit they are verified end to end against a local mock HTTP server, not yet against a live WordPress/Ghost site. That is why Early Access is $19 (regular $39 after live-site verification).
- **English-first.** The word counter, cliché list and numeric-claim parser are tuned for English posts. Other languages work, but thresholds and phrase lists may need tuning via `config.yaml`.
- **No model calls anywhere.** The gate is deterministic: the same draft always gives the same result. It checks structure, not facts or taste — a human read is still required before publishing.
- **This repository is the Lite edition only.** It does not contain the paid publishers (WordPress, Ghost, Markdown), the orchestrator, the other five skills, the docs, or the test suite.
- **Trademark.** Works with Claude Code (compatibility statement). Claude is a trademark of Anthropic. Independent product — not affiliated with, sponsored by, or endorsed by Anthropic.

## License

MIT — see `LICENSE.txt`. You may use, modify and share this Lite edition.
The paid AutoPublish — AI Blog QA & Auto-Publisher is a separate, single-user commercial product.
