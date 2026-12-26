"""kitlib.py — shared helpers for the AutoPublish Skills Kit pipeline (Lite edition).

Standard library only: the whole pipeline runs on Python 3.10+ with no
mandatory third-party packages. PyYAML is used when it is installed for
full YAML parsing; when it is missing, a small built-in parser handles the
config and front-matter subset this kit uses.

The free Lite edition never makes a network request: this copy has no HTTP
helper and imports no HTTP client.
"""
from __future__ import annotations

import copy
import html as _html
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

try:  # optional dependency
    import yaml as _yaml
except Exception:  # pragma: no cover - exercised when PyYAML is absent
    _yaml = None

KIT_NAME = "AutoPublish Skills Kit"
KIT_VERSION = "1.1.1"
NON_AFFILIATION_LINE = (
    "Independent product. Not affiliated with, sponsored by, or endorsed by Anthropic."
)

# Status words accepted on the command line / in front matter (any target).
VALID_STATUSES = (
    "draft", "publish", "published", "live", "public",
    "pending", "review", "schedule", "scheduled", "future",
)


class KitError(Exception):
    """Raised for expected, user-facing failures."""


class FrontMatterError(KitError):
    """Raised when front matter cannot be parsed."""


# ---------------------------------------------------------------------------
# Default configuration
# ---------------------------------------------------------------------------

DEFAULT_CONFIG: dict = {
    "site": {
        "name": "",
        "base_url": "",
        "author": "",
        "language": "en",
        "timezone": "UTC",
    },
    "publish": {
        "targets": ["markdown"],
        "output_dir": "out",
        "log_file": "out/publish_log.jsonl",
        "default_status": "",
        "default_tags": [],
    },
    "markdown": {
        "format": "hugo",
        "output_dir": "out",
    },
    "wordpress": {
        "base_url": "",
        "username": "",
        "application_password": "",
        "default_status": "",
        "category_ids": [],
        "timeout_seconds": 30,
    },
    "ghost": {
        "admin_api_url": "",
        "admin_key_id": "",
        "admin_key_secret": "",
        "api_version": "v5.0",
        "default_status": "",
        "timeout_seconds": 30,
    },
    "live_check": {
        "timeout_seconds": 20,
        "check_assets": False,
        "check_links": False,
        "max_assets": 40,
        "report_dir": "",
    },
    "qa": {
        "min_words": 1200,
        "max_words": 4000,
        "min_h2": 3,
        "max_h2": 14,
        "min_h3": 0,
        "min_images": 1,
        "min_internal_links": 1,
        "max_internal_links": 10,
        "min_external_links": 0,
        "require_alt_text": True,
        "require_sources_section": True,
        "require_faq_section": False,
        "require_ai_disclosure": False,
        "min_title_chars": 15,
        "max_title_chars": 70,
        "min_meta_description": 50,
        "max_meta_description": 160,
        "max_duplicate_sentences": 0,
        "require_front_matter_keys": ["title", "slug", "description", "tags", "date"],
        "banned_phrases": [
            "in today's fast-paced world",
            "in today's digital age",
            "it's important to note that",
            "delve into",
            "let's dive into",
            "let's dive in",
            "game-changer",
            "game changer",
            "unlock the power of",
            "revolutionize",
            "navigate the landscape",
            "in conclusion",
            "at the end of the day",
            "needless to say",
            "it goes without saying",
            "take it to the next level",
            "look no further",
            "in the realm of",
            "embark on a journey",
            "elevate your",
            "seamlessly integrate",
            "tapestry of",
        ],
        "placeholder_patterns": [
            "lorem ipsum",
            "todo",
            "tbd",
            "[insert",
            "placeholder text",
            "your keyword here",
        ],
    },
}


# ---------------------------------------------------------------------------
# Small YAML subset parser (fallback when PyYAML is not installed)
# ---------------------------------------------------------------------------

def _strip_comment(line: str) -> str:
    out: list[str] = []
    quote: str | None = None
    escaped = False
    for i, ch in enumerate(line):
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\" and quote == '"':
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            break
        out.append(ch)
    return "".join(out).rstrip()


def _parse_scalar(raw: str):
    s = raw.strip()
    if s == "":
        return ""
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            return json.loads(s)
        except Exception:
            return s[1:-1]
    if s in (">", "|", ">-", "|-", ">+", "|+"):
        raise FrontMatterError(
            "Block scalars (> or |) need PyYAML; install it with 'pip install PyYAML' or use a single-line value."
        )
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    low = s.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "~", "none"):
        return None
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        items: list = []
        cur: list[str] = []
        quote = None
        for ch in inner:
            if quote:
                cur.append(ch)
                if ch == quote:
                    quote = None
            elif ch in ("'", '"'):
                quote = ch
                cur.append(ch)
            elif ch == ",":
                item = "".join(cur).strip()
                if item:
                    items.append(_parse_scalar(item))
                cur = []
            else:
                cur.append(ch)
        tail = "".join(cur).strip()
        if tail:
            items.append(_parse_scalar(tail))
        return items
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return s


def _parse_block(lines: list[tuple[int, str]], i: int, indent: int):
    if lines[i][1].startswith("- ") or lines[i][1] == "-":
        items: list = []
        while (
            i < len(lines)
            and lines[i][0] == indent
            and (lines[i][1].startswith("- ") or lines[i][1] == "-")
        ):
            content = lines[i][1][1:].strip()
            i += 1
            if content == "":
                if i < len(lines) and lines[i][0] > indent:
                    value, i = _parse_block(lines, i, lines[i][0])
                    items.append(value)
                else:
                    items.append(None)
            else:
                items.append(_parse_scalar(content))
        return items, i

    mapping: dict = {}
    while (
        i < len(lines)
        and lines[i][0] == indent
        and not lines[i][1].startswith("- ")
        and lines[i][1] != "-"
    ):
        part = lines[i][1]
        if ":" not in part:
            raise FrontMatterError(f"Line is not a 'key: value' pair: {part[:80]!r}")
        key, _, rest = part.partition(":")
        key = key.strip().strip("'\"").strip()
        rest = rest.strip()
        i += 1
        if rest == "":
            if i < len(lines) and (
                lines[i][0] > indent
                or (
                    lines[i][0] == indent
                    and (lines[i][1].startswith("- ") or lines[i][1] == "-")
                )
            ):
                value, i = _parse_block(lines, i, lines[i][0])
                mapping[key] = value
            else:
                mapping[key] = ""
        else:
            mapping[key] = _parse_scalar(rest)
    return mapping, i


def simple_yaml_load(text: str) -> dict:
    """Parse the indentation-based YAML subset used by config and front matter."""
    rows: list[tuple[int, str]] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        cleaned = _strip_comment(raw)
        if not cleaned.strip():
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        rows.append((indent, cleaned.strip()))
    if not rows:
        return {}
    value, idx = _parse_block(rows, 0, rows[0][0])
    if idx < len(rows):
        raise FrontMatterError(f"Unexpected content near '{rows[idx][1][:80]}' (check indentation).")
    if not isinstance(value, dict):
        raise FrontMatterError("Top-level YAML value must be a mapping.")
    return value


def load_yaml_text(text: str) -> dict:
    """Load YAML text with PyYAML when available, else with the built-in parser."""
    if not text.strip():
        return {}
    if _yaml is not None:
        try:
            loaded = _yaml.safe_load(text)
        except Exception as exc:  # yaml.YAMLError and anything else malformed
            raise FrontMatterError(str(exc)) from exc
        if loaded is None:
            return {}
        if not isinstance(loaded, dict):
            raise FrontMatterError("YAML root must be a mapping of key: value pairs.")
        return _normalize_dates(loaded)
    return simple_yaml_load(text)


def _normalize_dates(value):
    if isinstance(value, dict):
        return {str(k): _normalize_dates(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize_dates(v) for v in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def _deep_merge(base: dict, override: dict, _path: str = "") -> dict:
    """Deep-merge override onto base; a non-mapping where a section belongs raises KitError.

    Config sections such as ``qa:``, ``publish:``, ``wordpress:`` and ``ghost:`` are
    mappings.  A scalar or an empty value in their place (for example a tab-indented
    YAML block read by the built-in parser, or ``qa: 5``) used to be copied over the
    default dict and crash later with an AttributeError.  It is now a clear KitError
    that names the section and how to fix the indentation.
    """
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        where = f"{_path}.{key}" if _path else str(key)
        if isinstance(out.get(key), dict):
            if not isinstance(value, dict):
                if value is None or (isinstance(value, str) and value == ""):
                    got = "an empty value"
                else:
                    got = f"a {type(value).__name__} ({value!r})"
                raise KitError(
                    f"Config section '{where}' must be a mapping of key: value pairs, but got {got}. "
                    f"Use spaces (not tabs) for indentation and indent each key under '{where}:' "
                    "by two spaces. Fix or remove that section in config.yaml."
                )
            out[key] = _deep_merge(out[key], value, where)
        else:
            out[key] = copy.deepcopy(value)
    return out


def default_config() -> dict:
    return copy.deepcopy(DEFAULT_CONFIG)


# ---------------------------------------------------------------------------
# .env file and AUTOPUBLISH_* environment-variable overrides
# ---------------------------------------------------------------------------

ENV_PREFIX = "AUTOPUBLISH_"
# Names that are read by the kit itself rather than mapped onto a config key.
ENV_RESERVED = {"AUTOPUBLISH_ENV_FILE"}
ENV_OVERRIDES = {
    "AUTOPUBLISH_SITE_NAME": "site.name",
    "AUTOPUBLISH_SITE_BASE_URL": "site.base_url",
    "AUTOPUBLISH_SITE_AUTHOR": "site.author",
    "AUTOPUBLISH_SITE_LANGUAGE": "site.language",
    "AUTOPUBLISH_PUBLISH_TARGETS": "publish.targets",
    "AUTOPUBLISH_PUBLISH_OUTPUT_DIR": "publish.output_dir",
    "AUTOPUBLISH_PUBLISH_LOG_FILE": "publish.log_file",
    "AUTOPUBLISH_PUBLISH_DEFAULT_STATUS": "publish.default_status",
    "AUTOPUBLISH_MARKDOWN_FORMAT": "markdown.format",
    "AUTOPUBLISH_WORDPRESS_BASE_URL": "wordpress.base_url",
    "AUTOPUBLISH_WORDPRESS_USERNAME": "wordpress.username",
    "AUTOPUBLISH_WORDPRESS_APPLICATION_PASSWORD": "wordpress.application_password",
    "AUTOPUBLISH_WORDPRESS_DEFAULT_STATUS": "wordpress.default_status",
    "AUTOPUBLISH_GHOST_ADMIN_API_URL": "ghost.admin_api_url",
    "AUTOPUBLISH_GHOST_ADMIN_KEY_ID": "ghost.admin_key_id",
    "AUTOPUBLISH_GHOST_ADMIN_KEY_SECRET": "ghost.admin_key_secret",
    "AUTOPUBLISH_GHOST_API_VERSION": "ghost.api_version",
    "AUTOPUBLISH_GHOST_DEFAULT_STATUS": "ghost.default_status",
}
_LIST_ENV_KEYS = {"AUTOPUBLISH_PUBLISH_TARGETS"}


def parse_dotenv_text(text: str) -> dict[str, str]:
    """Parse KEY=VALUE lines (the .env subset: comments, quotes, optional 'export')."""
    values: dict[str, str] = {}
    for raw in text.replace("\r\n", "\n").lstrip("\ufeff").split("\n"):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        value = value.strip()
        value = _strip_comment(value).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values


def load_dotenv(path: str | Path | None = None) -> list[str]:
    """Load KEY=VALUE lines from a .env file into os.environ without overriding existing vars.

    Search order: the explicit path, $AUTOPUBLISH_ENV_FILE, ./.env, <kit root>/.env.
    The first file that exists is used. Returns the variable names that were set.
    """
    candidates: list[Path] = []
    if path is not None:
        candidates.append(Path(path))
    env_file = os.environ.get("AUTOPUBLISH_ENV_FILE")
    if env_file:
        candidates.append(Path(env_file))
    candidates.append(Path.cwd() / ".env")
    candidates.append(Path(__file__).resolve().parents[1] / ".env")
    loaded: list[str] = []
    seen: set[str] = set()
    for cand in candidates:
        key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        try:
            if not cand.is_file():
                continue
            text = cand.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        for name, value in parse_dotenv_text(text).items():
            if name not in os.environ:
                os.environ[name] = value
                loaded.append(name)
        break  # the first .env found wins
    return loaded


def apply_env_overrides(cfg: dict) -> dict:
    """Overlay non-empty AUTOPUBLISH_* environment variables onto a config mapping."""
    for env_name, dotted in ENV_OVERRIDES.items():
        raw = os.environ.get(env_name)
        if raw is None or not str(raw).strip():
            continue
        section, _, key = dotted.partition(".")
        if env_name in _LIST_ENV_KEYS:
            value = [v.strip() for v in str(raw).split(",") if v.strip()]
        else:
            value = str(raw).strip()
        if isinstance(cfg.get(section), dict):
            cfg[section][key] = value
    return cfg


def load_config(path: str | Path | None = None) -> dict:
    """Return the built-in defaults deep-merged with a YAML config file and env overrides.

    A .env file (if one exists) is loaded first, then any non-empty
    AUTOPUBLISH_* environment variable overrides the matching config key.
    """
    load_dotenv()
    cfg = default_config()
    if path is not None:
        p = Path(path)
        if not p.exists():
            raise KitError(f"Config file not found: {p}")
        try:
            text = p.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise KitError(f"Cannot read config file '{p}': {exc}") from exc
        try:
            data = load_yaml_text(text)
        except Exception as exc:
            raise KitError(f"Config file is not valid YAML: {exc}") from exc
        if not isinstance(data, dict):
            raise KitError(
                "Config file is not valid YAML: the top level must be a mapping of section: value pairs."
            )
        cfg = _deep_merge(cfg, data)
    # An empty list in config.yaml means "not set" for these list-valued defaults.
    for key in ("banned_phrases", "placeholder_patterns", "require_front_matter_keys"):
        if not cfg["qa"].get(key):
            cfg["qa"][key] = list(DEFAULT_CONFIG["qa"][key])
    apply_env_overrides(cfg)
    return cfg


def cfg_get(cfg: dict, dotted: str, default=None):
    cur = cfg
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return default if cur is None else cur


def as_int(value, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip():
        try:
            return int(float(value.strip()))
        except ValueError:
            return default
    return default


def as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("true", "yes", "on", "1"):
            return True
        if v in ("false", "no", "off", "0"):
            return False
    if isinstance(value, int):
        return bool(value)
    return default


def as_list(value, default: list) -> list:
    if isinstance(value, list):
        return value if value else list(default)
    if isinstance(value, tuple):
        return list(value) if value else list(default)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return list(default)
        if "," in s:
            return [x.strip() for x in s.split(",") if x.strip()]
        return [s]
    return list(default)


def kit_cfg_int(cfg: dict, dotted: str, default: int) -> int:
    return as_int(cfg_get(cfg, dotted, default), default)


def kit_cfg_bool(cfg: dict, dotted: str, default: bool) -> bool:
    return as_bool(cfg_get(cfg, dotted, default), default)


# ---------------------------------------------------------------------------
# Front matter
# ---------------------------------------------------------------------------

class FrontMatter:
    def __init__(
        self,
        data: dict | None,
        body: str,
        raw: str | None,
        errors: list[str],
        line_offset: int = 0,
    ):
        self.data = data or {}
        self.body = body
        self.raw = raw
        self.errors = errors
        # File line number = body line number + line_offset
        self.line_offset = line_offset


def split_front_matter(text: str) -> FrontMatter:
    """Split a Markdown document into YAML front matter and body."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    lines = text.split("\n")
    if lines and lines[0].strip() == "---":
        end = None
        for i in range(1, len(lines)):
            if lines[i].strip() in ("---", "..."):
                end = i
                break
        if end is None:
            return FrontMatter(
                {},
                "\n".join(lines[1:]),
                None,
                ["Front matter starts with '---' but has no closing '---'."],
            )
        raw = "\n".join(lines[1:end])
        body = "\n".join(lines[end + 1 :])
        offset = end + 1  # number of file lines that precede body line 1
        try:
            data = load_yaml_text(raw)
            return FrontMatter(data, body, raw, [], offset)
        except Exception as exc:
            return FrontMatter({}, body, raw, [f"Could not parse front matter: {exc}"], offset)
    return FrontMatter({}, text, None, [], 0)


def _yaml_scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return '""'
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return '"' + value.isoformat() + '"'
    return json.dumps(str(value), ensure_ascii=False)


def _dump_map_lines(data: dict, indent: int, out: list[str]) -> None:
    pad = " " * indent
    for key, value in data.items():
        if isinstance(value, dict):
            if not value:
                out.append(f"{pad}{key}: {{}}")
            else:
                out.append(f"{pad}{key}:")
                _dump_map_lines(value, indent + 2, out)
        elif isinstance(value, (list, tuple)):
            if not value:
                out.append(f"{pad}{key}: []")
            else:
                out.append(f"{pad}{key}:")
                for item in value:
                    if isinstance(item, dict):
                        out.append(f"{pad}  -")
                        _dump_map_lines(item, indent + 4, out)
                    else:
                        out.append(f"{pad}  - {_yaml_scalar(item)}")
        else:
            out.append(f"{pad}{key}: {_yaml_scalar(value)}")


def dump_front_matter(data: dict) -> str:
    """Serialize a mapping as YAML front matter with deterministic ordering."""
    out = ["---"]
    _dump_map_lines(data, 0, out)
    out.append("---")
    return "\n".join(out)


def compose_draft(data: dict, body: str) -> str:
    return dump_front_matter(data) + "\n" + body.lstrip("\n")


def slugify(text: str) -> str:
    """ASCII slug: lowercase letters, digits and single hyphens; never empty."""
    s = str(text).strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s or "untitled"


def safe_filename(slug: str) -> str:
    """Slug reduced to [a-z0-9-] so it can never traverse directories."""
    cleaned = re.sub(r"[^a-z0-9-]+", "-", str(slug).lower()).strip("-")
    return cleaned or "untitled"


def validate_status(value) -> str:
    """Validate a status word; empty means 'not set'."""
    if value is None or str(value).strip() == "":
        return ""
    key = str(value).strip().lower()
    if key not in VALID_STATUSES:
        raise KitError(
            f"Unknown status '{value}'. Valid statuses: {', '.join(VALID_STATUSES)}."
        )
    return key


# ---------------------------------------------------------------------------
# Minimal Markdown -> HTML conversion (for WordPress and Ghost bodies)
# ---------------------------------------------------------------------------

_SAFE_SCHEME_RE = re.compile(r"^(?:https?://|mailto:)", re.I)
_ANY_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def _sanitize_url(url: str) -> str:
    """Allowlist URL sanitizer: http(s), mailto, fragment and relative paths only."""
    raw = str(url or "").strip().strip("<>").strip()
    cleaned = re.sub(r"[\x00-\x20\x7f]+", "", raw)
    if not cleaned:
        return "#"
    if cleaned.startswith(("#", "/", "./")):
        return cleaned
    if _SAFE_SCHEME_RE.match(cleaned):
        return cleaned
    if _ANY_SCHEME_RE.match(cleaned):
        return "#"  # javascript:, data:, vbscript:, file: and any other scheme
    return cleaned  # relative path or bare domain/path


_INLINE_CODE = re.compile(r"`([^`]+)`")
# A link/image destination may contain one level of balanced parentheses, e.g.
# https://en.wikipedia.org/wiki/Python_(programming_language)
_DEST = r"([^()\s]*(?:\([^()\s]*\)[^()\s]*)*)"
_IMG_MD = re.compile(r"!\[([^\]]*)\]\(" + _DEST + r"(?:\s+\"[^\"]*\")?\)")
_LINK_MD = re.compile(r"\[([^\]]+)\]\(" + _DEST + r"(?:\s+\"[^\"]*\")?\)")
_AUTOLINK_RE = re.compile(r"<((?:https?://|mailto:)[^\s<>]+)>", re.I)
_HTML_IMG_INLINE_RE = re.compile(r"<img\b([^>]*)>", re.I)


def _html_attr(attrs: str, name: str) -> str | None:
    """Return one attribute value from an HTML tag's attribute string (or None)."""
    m = re.search(r"\b" + name + r"\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", attrs, re.I)
    if not m:
        return None
    return next((g for g in m.groups() if g is not None), "")


def _emphasis(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"__(.+?)__", r"<strong>\1</strong>", text)
    text = re.sub(r"~~(.+?)~~", r"<del>\1</del>", text)
    text = re.sub(r"(?<![\w*])\*([^*\n]+?)\*(?![\w*])", r"<em>\1</em>", text)
    text = re.sub(r"(?<![\w_])_([^_\n]+?)_(?![\w_])", r"<em>\1</em>", text)
    return text


def _inline_md(text: str) -> str:
    placeholders: dict[str, str] = {}

    def _stash(fragment: str) -> str:
        key = f"\x00H{len(placeholders)}\x00"
        placeholders[key] = fragment
        return key

    def _code(m):
        return _stash("<code>" + _html.escape(m.group(1)) + "</code>")

    def _plain_alt(value: str) -> str:
        """Resolve stashed fragments to plain text for an alt attribute (no tags)."""
        for _ in range(10):
            pending = [key for key in placeholders if key in value]
            if not pending:
                break
            for key in pending:
                value = value.replace(
                    key, re.sub(r"<[^>]+>", "", _html.unescape(placeholders[key]))
                )
        return value

    text = _INLINE_CODE.sub(_code, text)

    def _html_img(m):
        attrs = m.group(1)
        src = _html_attr(attrs, "src")
        if src is None or not src.strip():
            return m.group(0)  # no usable src: leave it to be escaped as text
        alt = _html_attr(attrs, "alt") or ""
        alt = _plain_alt(_html.unescape(alt))
        src_clean = _sanitize_url(_html.unescape(src))
        return _stash(
            f'<img src="{_html.escape(src_clean, quote=True)}"'
            f' alt="{_html.escape(alt, quote=True)}" loading="lazy">'
        )

    text = _HTML_IMG_INLINE_RE.sub(_html_img, text)

    def _autolink(m):
        url = _sanitize_url(m.group(1))
        return _stash(
            f'<a href="{_html.escape(url, quote=True)}">{_html.escape(m.group(1), quote=False)}</a>'
        )

    text = _AUTOLINK_RE.sub(_autolink, text)
    text = _html.escape(text, quote=False)

    def _img(m):
        alt = _plain_alt(_html.unescape(m.group(1)))
        src = _sanitize_url(_html.unescape(m.group(2)))
        return _stash(
            f'<img src="{_html.escape(src, quote=True)}"'
            f' alt="{_html.escape(alt, quote=True)}" loading="lazy">'
        )

    text = _IMG_MD.sub(_img, text)

    def _link(m):
        label = _emphasis(m.group(1))
        href = _sanitize_url(_html.unescape(m.group(2)))
        return _stash(f'<a href="{_html.escape(href, quote=True)}">{label}</a>')

    text = _LINK_MD.sub(_link, text)
    text = _emphasis(text)
    # Stashed fragments can contain earlier placeholder keys (code inside a link
    # label, a link inside a table cell, ...), so expand until none is left.
    for _ in range(20):
        pending = [key for key in placeholders if key in text]
        if not pending:
            break
        for key in pending:
            text = text.replace(key, placeholders[key])
    return text


_HR_RE = re.compile(r"^(\*\s*){3,}$|^(-\s*){3,}$|^(_\s*){3,}$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_UL_ITEM_RE = re.compile(r"^([ \t]*)[-*+]\s+(.*)$")
_OL_ITEM_RE = re.compile(r"^([ \t]*)\d+[.)]\s+(.*)$")
_TASK_RE = re.compile(r"^\[([ xX])\]\s+(.*)$")


def _indent_width(ws: str) -> int:
    return len(ws.replace("\t", "    "))


def _split_table_row(line: str) -> list[str]:
    """Split a GFM table row on unescaped pipes, ignoring pipes inside code spans."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells: list[str] = []
    cur: list[str] = []
    in_code = False
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            cur.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            cur.append(ch)
            i += 1
            continue
        if ch == "|" and not in_code:
            cells.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    cells.append("".join(cur).strip())
    return cells


def _is_table_separator(line: str) -> bool:
    """True for a GFM delimiter row such as |---|:---:|---:|"""
    s = line.strip()
    if "|" not in s or "-" not in s:
        return False
    cells = _split_table_row(s)
    if not cells:
        return False
    return all(re.fullmatch(r":?-{1,}:?", cell.strip()) for cell in cells)


def _table_alignments(sep_line: str) -> list[str]:
    aligns: list[str] = []
    for cell in _split_table_row(sep_line):
        c = cell.strip()
        if c.startswith(":") and c.endswith(":"):
            aligns.append("center")
        elif c.endswith(":"):
            aligns.append("right")
        elif c.startswith(":"):
            aligns.append("left")
        else:
            aligns.append("")
    return aligns


def _render_table(header_line: str, sep_line: str, rows: list[str]) -> str:
    headers = _split_table_row(header_line)
    aligns = _table_alignments(sep_line)
    ncols = max(len(headers), len(aligns)) or 1
    aligns = (aligns + [""] * ncols)[:ncols]

    def cell_html(tag: str, text: str, align: str) -> str:
        attr = f' style="text-align:{align}"' if align else ""
        return f"<{tag}{attr}>{_inline_md(text)}</{tag}>"

    parts = ["<table>", "<thead>", "<tr>"]
    for idx in range(ncols):
        text = headers[idx] if idx < len(headers) else ""
        parts.append(cell_html("th", text, aligns[idx]))
    parts.extend(["</tr>", "</thead>"])
    if rows:
        parts.append("<tbody>")
        for row in rows:
            cells = _split_table_row(row)
            parts.append("<tr>")
            for idx in range(ncols):
                text = cells[idx] if idx < len(cells) else ""
                parts.append(cell_html("td", text, aligns[idx]))
            parts.append("</tr>")
        parts.append("</tbody>")
    parts.append("</table>")
    return "\n".join(parts)


def markdown_to_html(md: str) -> str:
    """Convert the Markdown subset used by drafts into clean semantic HTML.

    Supports headings, paragraphs, nested ordered/unordered lists and task
    items, GFM tables, blockquotes, fenced code, links, images, autolinks,
    emphasis, strikethrough and horizontal rules.
    """
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    para: list[str] = []
    list_stack: list[list] = []  # [kind, indent_width]
    li_open = False
    in_code = False
    code_lang = ""
    code_lines: list[str] = []

    def flush_para():
        if para:
            out.append("<p>" + _inline_md(" ".join(x.strip() for x in para)) + "</p>")
            para.clear()

    def close_lists():
        nonlocal li_open
        while list_stack:
            if li_open:
                out.append("</li>")
            out.append(f"</{list_stack.pop()[0]}>")
            li_open = True  # the parent <li> (if any) is still open until its own list closes
        li_open = False

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            if not in_code:
                flush_para()
                close_lists()
                in_code = True
                code_lang = stripped[3:].strip()
                code_lines = []
            else:
                lang_attr = (
                    f' class="language-{_html.escape(code_lang, quote=True)}"'
                    if code_lang
                    else ""
                )
                out.append(
                    f"<pre><code{lang_attr}>"
                    + _html.escape("\n".join(code_lines))
                    + "</code></pre>"
                )
                in_code = False
            i += 1
            continue
        if in_code:
            code_lines.append(line)
            i += 1
            continue
        if not stripped:
            flush_para()
            if list_stack:
                # A blank line inside a list (a "loose" list) keeps the list
                # open when the next non-blank line is another list item.
                j = i + 1
                while j < len(lines) and not lines[j].strip():
                    j += 1
                if j < len(lines) and (_UL_ITEM_RE.match(lines[j]) or _OL_ITEM_RE.match(lines[j])):
                    i = j
                    continue
            close_lists()
            i += 1
            continue
        if _HR_RE.match(stripped):
            flush_para()
            close_lists()
            out.append("<hr>")
            i += 1
            continue
        m = _HEADING_RE.match(stripped)
        if m:
            flush_para()
            close_lists()
            level = len(m.group(1))
            out.append(f"<h{level}>" + _inline_md(m.group(2)) + f"</h{level}>")
            i += 1
            continue
        if stripped.startswith(">"):
            flush_para()
            close_lists()
            quoted: list[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quoted.append(lines[i].strip()[1:].strip())
                i += 1
            out.append("<blockquote><p>" + _inline_md(" ".join(quoted)) + "</p></blockquote>")
            continue
        # ---- GFM table: header row + delimiter row --------------------------
        if "|" in stripped and i + 1 < len(lines) and _is_table_separator(lines[i + 1]):
            flush_para()
            close_lists()
            header_line = stripped
            sep_line = lines[i + 1].strip()
            i += 2
            rows: list[str] = []
            while i < len(lines):
                row = lines[i].strip()
                if (
                    not row
                    or "|" not in row
                    or row.startswith("```")
                    or row.startswith(">")
                    or _HEADING_RE.match(row)
                    or _HR_RE.match(row)
                    or _UL_ITEM_RE.match(lines[i])
                    or _OL_ITEM_RE.match(lines[i])
                ):
                    break
                rows.append(row)
                i += 1
            out.append(_render_table(header_line, sep_line, rows))
            continue
        # ---- lists (nested, mixed ordered/unordered, task items) -----------
        mu = _UL_ITEM_RE.match(line)
        mo = None if mu else _OL_ITEM_RE.match(line)
        if mu or mo:
            flush_para()
            lm = mu or mo
            indent = _indent_width(lm.group(1))
            kind = "ul" if mu else "ol"
            item_text = lm.group(2)
            while list_stack and indent < list_stack[-1][1]:
                if li_open:
                    out.append("</li>")
                out.append(f"</{list_stack.pop()[0]}>")
                li_open = True  # the parent item that holds this nested list is still open
            if not list_stack or indent > list_stack[-1][1]:
                out.append(f"<{kind}>")
                list_stack.append([kind, indent])
                li_open = False
            elif list_stack[-1][0] != kind:
                if li_open:
                    out.append("</li>")
                out.append(f"</{list_stack.pop()[0]}>")
                out.append(f"<{kind}>")
                list_stack.append([kind, indent])
                li_open = False
            elif li_open:
                out.append("</li>")
            task = _TASK_RE.match(item_text)
            if task:
                checked = " checked" if task.group(1).lower() == "x" else ""
                out.append(
                    f'<li class="task"><input type="checkbox" disabled{checked}> '
                    + _inline_md(task.group(2))
                )
            else:
                out.append("<li>" + _inline_md(item_text))
            li_open = True
            i += 1
            continue
        # Indented text right after a list item continues that item.
        if list_stack and li_open and out and out[-1].startswith("<li") and line[:1] in (" ", "\t"):
            out[-1] = out[-1] + " " + _inline_md(stripped)
            i += 1
            continue
        if list_stack:
            close_lists()
        para.append(line)
        i += 1

    flush_para()
    close_lists()
    if in_code:  # unclosed fence: emit what we have rather than losing it
        out.append("<pre><code>" + _html.escape("\n".join(code_lines)) + "</code></pre>")
    return "\n".join(out)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_datetime(value) -> datetime | None:
    """Parse YYYY-MM-DD or ISO 8601 into an aware UTC datetime (or None).

    Naive values (no timezone offset) are treated as UTC. A calendar-invalid
    date such as 2026-02-30 returns None instead of raising.
    """
    if value in (None, "") or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)
    else:
        s = str(value).strip()
        if not s:
            return None
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
                dt = datetime.strptime(s, "%Y-%m-%d")
            else:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except (ValueError, OverflowError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_valid_iso_date(value) -> bool:
    return parse_iso_datetime(value) is not None


def configure_stdout() -> None:
    """Make print() safe for non-ASCII text on legacy Windows code pages."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
