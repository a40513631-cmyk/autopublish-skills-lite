---
name: draft-writer
description: Write a long-form SEO blog draft in Markdown with YAML front matter from a short topic brief, following the rules of the bundled QA gate (word count, headings, banned phrases, links, alt text, sources). Use when the user says "write the draft", "write the article", "draft this post", or "turn this idea into a post".
license: "MIT — see LICENSE.txt"
metadata:
  version: "1.0.0"
  edition: "lite"
---

# Draft Writer — free Lite edition

You write one complete Markdown draft: YAML front matter plus body, saved to
`drafts/<slug>.md`. The draft must pass `pipeline/qa_gate.py` (bundled in this
Lite edition) with zero errors before the user publishes it.

Run every command from the folder that contains `pipeline/` and `samples/`.
On Windows use `python` (or `py -3`) where the examples say `python3`.

## When to use this skill

- The user has a topic idea (a sentence is enough) and wants the article drafted.
- A draft failed `python3 pipeline/qa_gate.py drafts/<slug>.md` and needs a fix.

## Inputs

| Input | Where it comes from | Required |
|---|---|---|
| Topic title | user message, or `samples/topic.sample.json` as a template | Yes |
| Primary keyword | user message or derived from the title | Recommended |
| Audience and angle | user message | No |
| Target word count | user message, default 1200 (`qa.min_words` default) | No |
| Site style guide | optional; see the style-guide template mentioned in the full kit | No |

If the user gives only a keyword, pick a concrete angle yourself and state it
in one line before writing.

## Output

`drafts/<slug>.md` — YAML front matter followed by the Markdown body.

### Front matter schema (required keys checked by the gate)

```yaml
---
title: "Balcony Vegetable Gardening for Beginners: A 30-Day Starter Plan"   # 15-70 chars
slug: "balcony-vegetable-gardening-30-day-starter-plan"                     # lowercase, hyphens only
description: "A realistic 30-day plan to start a productive balcony vegetable garden, from sun mapping and soil mix to watering and your first harvest."  # 50-160 chars
tags: ["balcony-gardening", "container-gardening", "vegetables", "beginners"]
date: "2026-01-15"                                                          # YYYY-MM-DD (ISO 8601)
author: "Alex Morgan"                                                       # optional
status: "draft"                                                             # draft | publish
hero_image: "/images/balcony-garden-hero.jpg"                               # optional
hero_image_alt: "Three fabric grow bags with tomato and lettuce plants along a sunny apartment balcony"  # optional
---
```

### Body rules the QA gate enforces (`pipeline/qa_gate.py`)

| Rule | Default | How to satisfy it |
|---|---|---|
| Word count | 1200–4000 | Count only prose words; expand substance, never filler |
| H2 headings | at least 3, at most 14 | No H1 in the body — the title lives in front matter |
| H3 headings | must sit under an H2 | Never jump from H2 straight to H4 |
| Duplicate headings | none | Vary the wording or merge the sections |
| Banned phrases | 22 AI clichés | Never use "delve into", "game-changer", "in conclusion", "in today's fast-paced world", etc. |
| Placeholder text | none | No "TODO", "TBD", "lorem ipsum", "[insert …" |
| Duplicate sentences | 0 repeats of 40+ char sentences | Every sentence must carry new information |
| Internal links | at least 1 | Link with a relative path: `[anchor](/path/)` |
| External links | 0 minimum | Cite sources as `[Name](https://…)` |
| Image alt text | every image | Descriptive alt, 5–125 chars, no "image"/"photo"/"hero" |
| Images | at least 1 | `![descriptive alt](/images/file.jpg)` |
| Numeric claims | cited + Sources section | Put an inline source link in the same paragraph as the number; finish with `## Sources` |
| FAQ section | optional | `## FAQ` + H3 questions ending in `?` |
| AI disclosure | optional | `*This draft was prepared with AI assistance and reviewed by a human editor.*` |

Numeric-claim pattern the gate looks for: percentages (`45%`), dollar amounts
(`$60`), `N million/billion/thousand`, and `Nx`/`N times`. If a paragraph has
one, the same paragraph needs `](https://` or `[1]`.

## Workflow

1. **Confirm the brief**: title, slug, description, target words, internal
   links and sources. Ask one short question only if the audience is unclear.
2. **Write the front matter first** using the schema above, then a blank line.
3. **Write the intro (2 short paragraphs).** Open with a concrete, specific
   benefit or scene; state who the post is for and what they will walk away
   with. No throat-clearing ("In this article we will…").
4. **Write 4–8 H2 sections** with a few H3 subsections at 150–320 words each.
   One idea per paragraph, 2–4 sentences per paragraph. Prefer concrete
   instructions and examples over adjectives.
5. **Handle every fact honestly.** Numbers get an inline source link in the
   same paragraph. If you cannot source it, write it as a range, an estimate
   clearly labelled as such, or drop it. Never invent a URL, a study or a quote.
6. **Add the image(s)** with specific alt text:
   `![Three fabric grow bags with tomato seedlings on a sunny balcony](/images/balcony-garden-setup.jpg)`.
7. **Write the FAQ** as H3 questions under `## FAQ` (optional) and finish with
   `## Sources` listing every source you cited.
8. **Run the gate and iterate:**

   ```bash
   python3 pipeline/qa_gate.py drafts/<slug>.md
   ```

   Fix every line listed under `ERRORS:`, rerun, and repeat (at most 3 passes).
   Do not hand the draft back while the status is `FAIL`. (`python
   pipeline/qa_gate.py drafts/<slug>.md --json` gives the machine report.)
9. **Report** the file path, the gate result, and anything the user must
   verify by hand (facts, images).

## Do not

- Do not use an H1 in the body; the title is in front matter.
- Do not write "in conclusion", "delve into", "let's dive into", "let's dive in",
  "game-changer", "game changer", "unlock the power of", "revolutionize",
  "in the realm of", "look no further", "elevate your", "seamlessly integrate",
  "tapestry of", "needless to say", "it goes without saying",
  "take it to the next level", "at the end of the day",
  "navigate the landscape", "embark on a journey", "it's important to note that",
  "in today's fast-paced world", "in today's digital age".
- Do not cite a statistic without a link in the same paragraph.
- Do not write first-hand claims ("we tested") you did not actually test.
- Do not promise rankings, traffic or income.
- Do not leave placeholder text, empty links `[text]()`, or `http://` links.
- Do not give medical, legal or financial advice.
- Do not repeat the exact same sentence twice in the draft.

## Self-check before handoff

- [ ] `python3 pipeline/qa_gate.py drafts/<slug>.md` prints `STATUS: PASS`
- [ ] title 15–70 chars, description 50–160 chars, slug lowercase-hyphen
- [ ] every number has an inline source link and appears in `## Sources`
- [ ] every image has descriptive alt text
- [ ] the AI-disclosure line is present if the user wants it

## Example (excerpt of a passing draft)

```markdown
---
title: "Balcony Vegetable Gardening for Beginners: A 30-Day Starter Plan"
slug: "balcony-vegetable-gardening-30-day-starter-plan"
description: "A realistic 30-day plan to start a productive balcony vegetable garden, from sun mapping and soil mix to watering and your first harvest."
tags: ["balcony-gardening", "container-gardening", "vegetables", "beginners"]
date: "2026-01-15"
status: "draft"
---

A balcony garden works because it removes the two biggest reasons people quit
gardening: time and space. You step outside with a mug of coffee, water three
pots in about ninety seconds, and head back inside.

![Three fabric grow bags with tomato seedlings and lettuce on a sunny apartment balcony](/images/balcony-garden-setup.jpg)

## Days 11 to 15: Mix the right soil and choose containers

Potting soil from the bag is a starting point, not a finished blend. A container
mix needs to hold moisture while still draining quickly, because roots that sit
in soggy soil for two days can begin to rot ([Penn State Extension](https://extension.psu.edu/)).
Our longer [soil mix guide](/balcony-garden/soil-mix-guide/) walks through the ratios.

## Sources

- [Penn State Extension](https://extension.psu.edu/) — container gardening and soil basics.
```

The complete passing sample is in `samples/draft.sample.md`; the failing
counter-example is `samples/draft_bad.sample.md`.

## Going further (optional)

This free Lite edition is two of the six steps of the full **AutoPublish
Skills Kit**: it adds `topic-radar`, `outline-builder`, `fact-check-gate`,
`visual-qa-gate` and `publish-and-log`, plus the orchestrator and publishers
for Markdown (Hugo / Astro / Jekyll), WordPress and Ghost, a publish log, 30
editor prompts and a Quick Start PDF. See the repository README for the link.
