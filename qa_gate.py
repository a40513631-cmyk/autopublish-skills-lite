#!/usr/bin/env python3
"""qa_gate.py — automated editorial QA gate for a Markdown draft.

Runs a fixed set of deterministic checks on a front-matter Markdown draft and
returns a PASS/FAIL verdict plus a JSON report and an exit code.

Checks: front matter, word count, heading structure, banned phrases,
placeholder text, duplicate sentences, links, image alt text, numeric claims
and sources, optional FAQ section, optional AI-disclosure line.

Usage:
  python3 pipeline/qa_gate.py samples/draft.sample.md
  python3 pipeline/qa_gate.py samples/draft.sample.md --json --report out/qa.json
  python3 pipeline/qa_gate.py samples/draft.sample.md --strict

Exit codes: 0 = PASS, 1 = FAIL, 2 = usage or input error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

try:
    import kitlib
except ImportError:  # allow running from any working directory
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import kitlib

TOOL_NAME = "autopublish-qa-gate"
TOOL_VERSION = kitlib.KIT_VERSION

_FENCE_RE = re.compile(r"```.*?```", re.S)
# Link destinations may hold one level of balanced parentheses (Wikipedia-style URLs).
_LINK_DEST = r"((?:[^()]|\([^()]*\))*)"
_LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(" + _LINK_DEST + r"\)")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(" + _LINK_DEST + r"\)")
_AUTOLINK_RE = re.compile(r"<(https?://[^\s<>]+|mailto:[^\s<>]+)>", re.I)
_HTML_IMG_RE = re.compile(r"<img\b[^>]*>", re.I)
_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
_PLACEHOLDER_HOST_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?"
    r"(?:example\.(?:com|org|net)|yourdomain\.com|your-site\.com|yourwebsite\.com|"
    r"yourblog\.com|localhost|127\.0\.0\.1)(?:[/:]|$)",
    re.I,
)
_NUMERIC_CLAIM_RE = re.compile(
    r"(?<![\w.])(?:"
    r"\d+(?:\.\d+)?\s?%"
    r"|\$\s?\d[\d,]*(?:\.\d+)?"
    r"|\d[\d,]*(?:\.\d+)?\s?(?:million|billion|thousand)\b"
    r"|\d+(?:\.\d+)?\s?(?:x|times)\b"
    r")",
    re.I,
)
_GENERIC_ALTS = {
    "image", "photo", "picture", "img", "screenshot", "hero", "thumbnail",
    "pic", "photo here", "image here", "alt", "alt text",
}


def _mask_code(text: str) -> str:
    """Blank out fenced code blocks while keeping line numbers intact."""
    return _FENCE_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _phrase_regex(phrase: str) -> re.Pattern:
    low = phrase.lower().replace("\u2019", "'")
    parts = low.split()
    if not parts:
        return re.compile(r"(?!x)x")  # never matches
    pat = r"\s+".join(re.escape(p) for p in parts)
    if re.match(r"[a-z0-9]", parts[0]):
        pat = r"(?<![a-z0-9])" + pat
    if re.search(r"[a-z0-9]$", parts[-1]):
        pat = pat + r"(?![a-z0-9])"
    return re.compile(pat)


def plain_text(text: str) -> str:
    """Markdown body reduced to plain prose for counting and sentence checks."""
    t = _mask_code(text)
    t = re.sub(r"`[^`\n]*`", " ", t)
    t = _IMAGE_RE.sub(" ", t)
    t = _LINK_RE.sub(r"\1", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"^[ \t]*#{1,6}[ \t]+", "", t, flags=re.M)
    t = re.sub(r"^[ \t]*[-*+][ \t]+", "", t, flags=re.M)
    t = re.sub(r"^[ \t]*\d+[.)][ \t]+", "", t, flags=re.M)
    t = re.sub(r"^[ \t]*>[ \t]?", "", t, flags=re.M)
    t = t.replace("**", " ").replace("__", " ").replace("~~", " ")
    return t


def count_words(plain: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]+(?:['\u2019-][A-Za-z0-9]+)*", plain))


def _is_true(value, default=False) -> bool:
    return kitlib.as_bool(value, default)


def run_qa(text: str, config: dict | None = None, source: str = "<draft>", strict: bool = False) -> dict:
    """Run every QA check on a draft and return the report dictionary."""
    cfg = config if config is not None else kitlib.load_config(None)
    fm = kitlib.split_front_matter(text)
    data = fm.data
    body = fm.body
    masked = _mask_code(body)
    plain = plain_text(body)
    words = count_words(plain)
    off = fm.line_offset  # front matter lines before body line 1

    errors: list[str] = []
    warnings: list[str] = []
    checks: list[dict] = []

    def add_check(cid: str, errs: list[str], warns: list[str], detail: str = "") -> None:
        status = "fail" if errs else ("warn" if warns else "pass")
        checks.append(
            {"id": cid, "status": status, "detail": detail, "errors": errs, "warnings": warns}
        )
        errors.extend(errs)
        warnings.extend(warns)

    def qint(key: str, default: int) -> int:
        return kitlib.kit_cfg_int(cfg, f"qa.{key}", default)

    def qbool(key: str, default: bool) -> bool:
        return kitlib.kit_cfg_bool(cfg, f"qa.{key}", default)

    # ---- 1. front matter --------------------------------------------------
    fm_errs: list[str] = []
    fm_warns: list[str] = []
    required_keys = kitlib.as_list(
        kitlib.cfg_get(cfg, "qa.require_front_matter_keys", None),
        kitlib.DEFAULT_CONFIG["qa"]["require_front_matter_keys"],
    )
    if fm.raw is None:
        fm_errs.append(
            "[front_matter] No YAML front matter found. The draft must start with a '---' block."
        )
    for err in fm.errors:
        fm_errs.append(f"[front_matter] {err}")
    for key in required_keys:
        value = data.get(key)
        if value is None or (isinstance(value, str) and not value.strip()) or (
            isinstance(value, list) and not value
        ):
            fm_errs.append(f"[front_matter] Required key '{key}' is missing or empty.")
    title = str(data.get("title", "") or "").strip()
    if title:
        max_title = qint("max_title_chars", 70)
        min_title = qint("min_title_chars", 15)
        if len(title) > max_title:
            fm_errs.append(
                f"[front_matter] title is {len(title)} characters (max {max_title}); shorten it for search results."
            )
        elif len(title) < min_title:
            fm_warns.append(
                f"[front_matter] title is only {len(title)} characters (min {min_title}); consider a more descriptive title."
            )
    slug = str(data.get("slug", "") or "").strip()
    if slug and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        fm_errs.append(
            f"[front_matter] slug '{slug}' must use lowercase letters, digits and single hyphens only."
        )
    desc = str(data.get("description", "") or "").strip()
    if desc:
        max_desc = qint("max_meta_description", 160)
        min_desc = qint("min_meta_description", 50)
        if len(desc) > max_desc:
            fm_errs.append(
                f"[front_matter] description is {len(desc)} characters (max {max_desc}); meta descriptions get truncated."
            )
        elif len(desc) < min_desc:
            fm_warns.append(
                f"[front_matter] description is only {len(desc)} characters (min {min_desc}); add more context."
            )
    tags = data.get("tags")
    if tags is not None and not isinstance(tags, list):
        fm_errs.append("[front_matter] tags must be a YAML list, e.g. tags: [gardening, beginners].")
    categories = data.get("categories")
    if categories is not None and not isinstance(categories, list):
        fm_errs.append("[front_matter] categories must be a YAML list, e.g. categories: [guides].")
    hero_image = str(data.get("hero_image", "") or "").strip()
    hero_alt = str(data.get("hero_image_alt", "") or "").strip()
    if hero_image and not hero_alt:
        fm_warns.append("[front_matter] hero_image is set but hero_image_alt is empty — describe the hero image.")
    elif hero_alt and (len(hero_alt) < 5 or hero_alt.lower() in _GENERIC_ALTS):
        fm_warns.append("[front_matter] hero_image_alt is generic or too short — describe the hero image.")
    date_value = data.get("date")
    if date_value not in (None, "") and not kitlib.is_valid_iso_date(date_value):
        fm_errs.append(
            f"[front_matter] date '{date_value}' is not a valid ISO date (use YYYY-MM-DD)."
        )
    detail_fm = (
        f"{len(required_keys)} required keys checked, title {len(title)} chars, description {len(desc)} chars"
        if fm.raw is not None
        else "no front matter"
    )
    add_check("front_matter", fm_errs, fm_warns, detail_fm)

    # ---- 2. word count ----------------------------------------------------
    wc_errs: list[str] = []
    min_words = qint("min_words", 1200)
    max_words = qint("max_words", 4000)
    if words < min_words:
        wc_errs.append(f"[word_count] Draft has {words} words; at least {min_words} required.")
    if max_words > 0 and words > max_words:
        wc_errs.append(f"[word_count] Draft has {words} words; more than the max of {max_words}.")
    add_check("word_count", wc_errs, [], f"{words} words (limits {min_words}-{max_words})")

    # ---- 3. heading structure --------------------------------------------
    hd_errs: list[str] = []
    hd_warns: list[str] = []
    headings: list[tuple[int, str, int]] = []
    for idx, line in enumerate(masked.split("\n"), start=1):
        m = _HEADING_RE.match(line.strip())
        if m:
            headings.append((len(m.group(1)), m.group(2).strip(), idx + off))
    h1 = [h for h in headings if h[0] == 1]
    h2 = [h for h in headings if h[0] == 2]
    h3 = [h for h in headings if h[0] == 3]
    if h1:
        hd_errs.append(
            f"[headings] Found an H1 heading in the body at line {h1[0][2]} ('{h1[0][1]}'); the title belongs in front matter."
        )
    min_h2 = qint("min_h2", 3)
    max_h2 = qint("max_h2", 14)
    if len(h2) < min_h2:
        hd_errs.append(f"[headings] Found {len(h2)} H2 headings; at least {min_h2} required.")
    if max_h2 > 0 and len(h2) > max_h2:
        hd_warns.append(f"[headings] Found {len(h2)} H2 headings; consider splitting above {max_h2}.")
    min_h3 = qint("min_h3", 0)
    if len(h3) < min_h3:
        hd_errs.append(f"[headings] Found {len(h3)} H3 headings; at least {min_h3} required.")
    previous = 0
    seen_heads: Counter = Counter()
    for level, text_value, line_no in headings:
        if not text_value:
            hd_errs.append(f"[headings] Empty heading at line {line_no}.")
        if previous and level > previous + 1:
            hd_errs.append(
                f"[headings] Heading level jumps from H{previous} to H{level} at line {line_no} ('{text_value}')."
            )
        previous = level
        key = re.sub(r"\s+", " ", text_value.lower()).strip()
        seen_heads[key] += 1
        if seen_heads[key] == 2:
            hd_errs.append(f"[headings] Duplicate heading at line {line_no}: '{text_value}'.")
    add_check(
        "headings",
        hd_errs,
        hd_warns,
        f"H2: {len(h2)}, H3: {len(h3)}" + (f", H1 in body: {len(h1)}" if h1 else ""),
    )

    # ---- 4. banned phrases -----------------------------------------------
    banned_errs: list[str] = []
    banned = kitlib.as_list(
        kitlib.cfg_get(cfg, "qa.banned_phrases", None),
        kitlib.DEFAULT_CONFIG["qa"]["banned_phrases"],
    )
    scan_body = re.sub(r"\]\([^)\n]*\)", "]()", masked)
    norm_body = scan_body.lower().replace("\u2019", "'")
    for phrase in banned:
        if not str(phrase).strip():
            continue
        rx = _phrase_regex(str(phrase))
        matches = list(rx.finditer(norm_body))
        if matches:
            lines = sorted({_line_of(norm_body, m.start()) + off for m in matches})
            line_list = ", ".join(str(n) for n in lines[:6])
            banned_errs.append(
                f"[banned_phrases] Banned/AI-cliché phrase \"{phrase}\" found {len(matches)} time(s) (line {line_list})."
            )
    add_check(
        "banned_phrases",
        banned_errs,
        [],
        f"{len(banned)} phrases checked",
    )

    # ---- 5. placeholder text ---------------------------------------------
    ph_errs: list[str] = []
    placeholders = kitlib.as_list(
        kitlib.cfg_get(cfg, "qa.placeholder_patterns", None),
        kitlib.DEFAULT_CONFIG["qa"]["placeholder_patterns"],
    )
    for pattern in placeholders:
        if not str(pattern).strip():
            continue
        rx = _phrase_regex(str(pattern))
        matches = list(rx.finditer(norm_body))
        if matches:
            lines = sorted({_line_of(norm_body, m.start()) + off for m in matches})
            ph_errs.append(
                f"[placeholder_text] Placeholder text \"{pattern}\" found at line {', '.join(str(n) for n in lines[:6])}."
            )
    add_check("placeholder_text", ph_errs, [], f"{len(placeholders)} patterns checked")

    # ---- 6. duplicate sentences ------------------------------------------
    dup_errs: list[str] = []
    max_dup = qint("max_duplicate_sentences", 0)
    sentence_seen: dict[str, list[int]] = {}
    sentence_original: dict[str, str] = {}
    for line_no, line in enumerate(plain.split("\n"), start=1):
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            norm = re.sub(r"[^a-z0-9 ]+", "", sentence.lower())
            norm = re.sub(r"\s+", " ", norm).strip()
            if len(norm) < 40:
                continue
            sentence_seen.setdefault(norm, []).append(line_no + off)
            sentence_original.setdefault(norm, sentence.strip())
    dup_count = 0
    total_dups = 0
    for norm, line_nos in sentence_seen.items():
        extra = len(line_nos) - 1
        if extra > max_dup:
            dup_count += 1
            total_dups += extra
            snippet = sentence_original[norm]
            if len(snippet) > 110:
                snippet = snippet[:107] + "..."
            dup_errs.append(
                f"[duplicate_sentences] Sentence repeated {len(line_nos)} times (lines {', '.join(str(n) for n in line_nos[:6])}): \"{snippet}\""
            )
    add_check(
        "duplicate_sentences",
        dup_errs,
        [],
        f"{dup_count} duplicated sentence(s), {total_dups} extra occurrence(s)",
    )

    # ---- 7. links ---------------------------------------------------------
    link_errs: list[str] = []
    link_warns: list[str] = []
    internal_links = 0
    external_links = 0
    for m in _LINK_RE.finditer(masked):
        anchor = m.group(1).strip()
        raw_target = m.group(2).strip()
        target = raw_target.split()[0] if raw_target else ""
        line_no = _line_of(masked, m.start()) + off
        if not target:
            link_errs.append(
                f"[links] Empty link URL at line {line_no} (anchor '{anchor[:40]}')."
            )
            continue
        if not anchor:
            link_errs.append(f"[links] Link at line {line_no} has no anchor text: ({target}).")
        low = target.lower()
        if low.startswith(("javascript:", "data:", "vbscript:")):
            link_errs.append(
                f"[links] Unsafe link scheme at line {line_no}: '{target[:60]}'."
            )
            continue
        if _PLACEHOLDER_HOST_RE.match(target):
            link_errs.append(
                f"[links] Placeholder URL at line {line_no}: '{target}' — replace it with a real source."
            )
        if target.startswith("#"):
            internal_links += 1
        elif re.match(r"^(https?:)?//", target, re.I) or low.startswith("mailto:"):
            external_links += 1
            if low.startswith("http://"):
                link_warns.append(
                    f"[links] Insecure http:// external link at line {line_no}: '{target[:60]}' — use https."
                )
        elif target.startswith(("/", "./", "../")):
            internal_links += 1
        elif re.match(r"^[\w.-]+\.[a-z]{2,}(/|$)", target, re.I):
            link_errs.append(
                f"[links] Link URL has no protocol at line {line_no}: '{target[:60]}' — use https://..."
            )
            external_links += 1
        else:
            internal_links += 1
    # autolinks: <https://example.com/page>
    for m in _AUTOLINK_RE.finditer(masked):
        target = m.group(1)
        line_no = _line_of(masked, m.start()) + off
        external_links += 1
        if _PLACEHOLDER_HOST_RE.match(target):
            link_errs.append(
                f"[links] Placeholder URL at line {line_no}: '{target}' — replace it with a real source."
            )
        if target.lower().startswith("http://"):
            link_warns.append(
                f"[links] Insecure http:// external link at line {line_no}: '{target[:60]}' — use https."
            )
    # bare URLs that are not formatted as Markdown links or autolinks
    without_links = _LINK_RE.sub("", masked)
    without_links = _IMAGE_RE.sub("", without_links)
    without_links = re.sub(r"<https?://[^>]+>", "", without_links)
    for m in re.finditer(r"https?://[^\s)\]>]+", without_links):
        link_warns.append(
            f"[links] Bare URL at line {_line_of(without_links, m.start()) + off}: '{m.group(0)[:60]}' — wrap it in [text](url)."
        )
    min_internal = qint("min_internal_links", 1)
    max_internal = qint("max_internal_links", 10)
    min_external = qint("min_external_links", 0)
    if internal_links < min_internal:
        link_errs.append(
            f"[links] Found {internal_links} internal link(s); at least {min_internal} required (e.g. /category/related-post/)."
        )
    if max_internal > 0 and internal_links > max_internal:
        link_warns.append(
            f"[links] Found {internal_links} internal links; consider trimming above {max_internal}."
        )
    if external_links < min_external:
        link_errs.append(
            f"[links] Found {external_links} external link(s); at least {min_external} required."
        )
    add_check(
        "links",
        link_errs,
        link_warns,
        f"internal: {internal_links}, external: {external_links}",
    )

    # ---- 8. images and alt text ------------------------------------------
    img_errs: list[str] = []
    img_warns: list[str] = []
    image_count = 0
    missing_alt = 0
    require_alt = qbool("require_alt_text", True)
    for m in _IMAGE_RE.finditer(masked):
        line_no = _line_of(masked, m.start()) + off
        alt = m.group(1).strip()
        raw_target = m.group(2).strip()
        src = raw_target.split()[0] if raw_target else ""
        image_count += 1
        if not src:
            img_errs.append(f"[images] Image at line {line_no} has no source path.")
        if _PLACEHOLDER_HOST_RE.match(src):
            img_warns.append(
                f"[images] Image at line {line_no} uses a placeholder host: '{src}'."
            )
        if src.lower().startswith("http://"):
            img_warns.append(
                f"[images] Insecure http:// image URL at line {line_no}: '{src[:60]}' — use https."
            )
        if not alt:
            missing_alt += 1
            if require_alt:
                img_errs.append(
                    f"[images] Image at line {line_no} is missing alt text: ![]({raw_target[:40]})."
                )
        else:
            if alt.lower() in _GENERIC_ALTS:
                img_warns.append(
                    f"[images] Image at line {line_no} has generic alt text '{alt}' — describe the picture."
                )
            elif len(alt) < 5:
                img_warns.append(
                    f"[images] Image at line {line_no} alt text is very short ('{alt}')."
                )
            if len(alt) > 125:
                img_warns.append(
                    f"[images] Image at line {line_no} alt text is {len(alt)} characters (recommended max 125)."
                )
    for m in _HTML_IMG_RE.finditer(masked):
        line_no = _line_of(masked, m.start()) + off
        tag = m.group(0)
        image_count += 1
        alt_match = re.search(r"\balt\s*=\s*(\"([^\"]*)\"|'([^']*)')", tag, re.I)
        alt_value = ""
        if alt_match:
            alt_value = (alt_match.group(2) or alt_match.group(3) or "").strip()
        if not alt_value:
            missing_alt += 1
            if require_alt:
                img_errs.append(f"[images] <img> tag at line {line_no} has no alt attribute.")
        elif alt_value.lower() in _GENERIC_ALTS:
            img_warns.append(
                f"[images] <img> tag at line {line_no} has generic alt text '{alt_value}' — describe the picture."
            )
        if re.search(r"\bsrc\s*=\s*[\"']http://", tag, re.I):
            img_warns.append(
                f"[images] Insecure http:// image URL in <img> at line {line_no} — use https."
            )
    min_images = qint("min_images", 1)
    if image_count < min_images:
        img_errs.append(
            f"[images] Found {image_count} image(s); at least {min_images} required."
        )
    add_check(
        "images",
        img_errs,
        img_warns,
        f"{image_count} image(s), {missing_alt} missing alt text",
    )

    # ---- 9. numeric claims and sources ------------------------------------
    claim_errs: list[str] = []
    claim_warns: list[str] = []
    claims_total = 0
    claims_uncited = 0
    blocks: list[tuple[int, list[str]]] = []
    current: list[str] = []
    start_line = 1
    for line_no, line in enumerate(masked.split("\n"), start=1):
        stripped_line = line.strip()
        if not stripped_line or _HEADING_RE.match(stripped_line):
            if current:
                blocks.append((start_line, current))
                current = []
            continue
        if not current:
            start_line = line_no
        current.append(line)
    if current:
        blocks.append((start_line, current))

    for block_start, block_lines in blocks:
        block_text = "\n".join(block_lines)
        found = list(_NUMERIC_CLAIM_RE.finditer(block_text))
        if not found:
            continue
        claims_total += len(found)
        cited = bool(
            re.search(r"\]\(\s*https?://|<https?://|\[\^|\[\d+\]|\(source[:) ]|—\s*source", block_text, re.I)
        )
        if not cited:
            claims_uncited += len(found)
            first = found[0]
            claim_line = block_start + block_text.count("\n", 0, first.start()) + off
            claim_msg = (
                f"[numeric_claims] Uncited numeric claim '{first.group(0).strip()}' at line {claim_line} — "
                "add an inline source link or a [1] reference."
            )
            if qbool("require_sources_section", True):
                claim_errs.append(claim_msg)
            else:
                claim_warns.append(claim_msg)

    sources_section = False
    sources_links = 0
    heading_rows: list[tuple[int, int, str]] = []
    for line_no, line in enumerate(masked.split("\n"), start=1):
        hm = _HEADING_RE.match(line.strip())
        if hm:
            heading_rows.append((line_no, len(hm.group(1)), hm.group(2).strip()))
    for idx, (line_no, level, text_value) in enumerate(heading_rows):
        if re.search(r"\b(sources?|references?|further reading)\b", text_value, re.I):
            sources_section = True
            end_line = len(masked.split("\n"))
            for nxt_line, nxt_level, _ in heading_rows[idx + 1 :]:
                if nxt_level <= level:
                    end_line = nxt_line - 1
                    break
            segment = "\n".join(masked.split("\n")[line_no:end_line])
            sources_links += len(_LINK_RE.findall(segment))
            sources_links += len(_AUTOLINK_RE.findall(segment))
    if sources_section and sources_links == 0:
        claim_errs.append(
            "[numeric_claims] A Sources section exists but contains no links — add at least one source URL."
        )
    require_sources = qbool("require_sources_section", True)
    if claims_total > 0 and require_sources and not sources_section:
        claim_errs.append(
            f"[numeric_claims] Found {claims_total} numeric claim(s) but no '## Sources' section with links."
        )
    if claims_uncited and claims_total and claims_uncited == claims_total:
        claim_errs.append(
            f"[numeric_claims] None of the {claims_total} numeric claim(s) has an inline source or reference."
        )
    add_check(
        "numeric_claims",
        claim_errs,
        claim_warns,
        f"{claims_total} numeric claim(s), {claims_uncited} uncited, sources section: "
        f"{'yes' if sources_section else 'no'} ({sources_links} link(s))",
    )

    # ---- 10. optional FAQ section -----------------------------------------
    if qbool("require_faq_section", False):
        faq_errs: list[str] = []
        has_faq_heading = any(
            re.search(r"\b(faq|frequently asked)\b", t, re.I) for _, _, t in heading_rows
        )
        question_heads = sum(1 for _, _, t in heading_rows if t.strip().endswith("?"))
        if not has_faq_heading or question_heads < 2:
            faq_errs.append(
                "[faq] No FAQ section found — add an '## FAQ' heading with at least two question headings."
            )
        add_check(
            "faq",
            faq_errs,
            [],
            f"FAQ heading: {'yes' if has_faq_heading else 'no'}, question headings: {question_heads}",
        )

    # ---- 11. optional AI-disclosure line -----------------------------------
    if qbool("require_ai_disclosure", False):
        ai_errs: list[str] = []
        if not re.search(
            r"ai[- ]assisted|generated with ai|ai disclosure|reviewed by a human editor",
            masked,
            re.I,
        ):
            ai_errs.append(
                "[ai_disclosure] No AI-disclosure line found (e.g. 'Draft prepared with AI assistance and reviewed by a human editor.')."
            )
        add_check(
            "ai_disclosure",
            ai_errs,
            [],
            "AI-disclosure line " + ("found" if not ai_errs else "missing"),
        )

    status = "FAIL" if errors else "PASS"
    if strict and warnings:
        status = "FAIL"
    exit_code = 0 if status == "PASS" else 1

    stats = {
        "words": words,
        "reading_time_min": max(1, round(words / 225)) if words else 0,
        "h2": len(h2),
        "h3": len(h3),
        "h1_in_body": len(h1),
        "images": image_count,
        "images_missing_alt": missing_alt,
        "links_internal": internal_links,
        "links_external": external_links,
        "numeric_claims": claims_total,
        "numeric_claims_uncited": claims_uncited,
        "sources_section": sources_section,
        "sources_links": sources_links,
        "duplicate_sentences": dup_count,
        "headings": len(headings),
    }

    return {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "file": source,
        "generated_at": kitlib.utc_now_iso(),
        "status": status,
        "passed": status == "PASS",
        "exit_code": exit_code,
        "strict": strict,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "stats": stats,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }


def format_human(report: dict) -> str:
    lines: list[str] = []
    s = report["stats"]
    lines.append(f"AutoPublish QA Gate v{report['version']}  ·  {report['file']}")
    lines.append(
        f"STATUS: {report['status']}   ({len(report['checks'])} checks, "
        f"{report['error_count']} error(s), {report['warning_count']} warning(s))"
    )
    lines.append(
        f"Words: {s['words']}  ·  H2: {s['h2']}  ·  H3: {s['h3']}  ·  Images: {s['images']}  ·  "
        f"Internal links: {s['links_internal']}  ·  External links: {s['links_external']}  ·  "
        f"Numeric claims: {s['numeric_claims']} (uncited {s['numeric_claims_uncited']})"
    )
    lines.append("")
    for check in report["checks"]:
        tag = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}[check["status"]]
        lines.append(f"  [{tag}] {check['id']} — {check['detail']}")
    if report["errors"]:
        lines.append("")
        lines.append("ERRORS:")
        for item in report["errors"]:
            lines.append(f"  - {item}")
    if report["warnings"]:
        lines.append("")
        lines.append("WARNINGS:")
        for item in report["warnings"]:
            lines.append(f"  - {item}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    kitlib.configure_stdout()
    parser = argparse.ArgumentParser(
        prog="qa_gate.py",
        description="Run the AutoPublish editorial QA gate on a Markdown draft.",
    )
    parser.add_argument("draft", help="Path to the Markdown draft (with YAML front matter).")
    parser.add_argument("--config", help="Path to config.yaml (optional; defaults are used when omitted).")
    parser.add_argument("--json", action="store_true", help="Print the full JSON report to stdout.")
    parser.add_argument("--report", help="Write the JSON report to this file path.")
    parser.add_argument(
        "--strict", action="store_true", help="Treat warnings as failures too."
    )
    parser.add_argument("--quiet", action="store_true", help="Print nothing but set the exit code.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {TOOL_VERSION}")
    args = parser.parse_args(argv)

    draft_path = Path(args.draft)
    try:
        text = draft_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"qa_gate: cannot read draft '{draft_path}': {exc}", file=sys.stderr)
        return 2
    try:
        config = kitlib.load_config(args.config) if args.config else kitlib.load_config(None)
    except kitlib.KitError as exc:
        print(f"qa_gate: {exc}", file=sys.stderr)
        return 2

    report = run_qa(text, config=config, source=str(draft_path), strict=args.strict)

    if args.report:
        out_path = Path(args.report)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"qa_gate: cannot write report '{out_path}': {exc}", file=sys.stderr)
            return 2

    if not args.quiet:
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_human(report))
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
