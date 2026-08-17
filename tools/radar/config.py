"""Load radar.config.yml.

Parses the small YAML subset the config file uses — nested keys, `- item`
lists, and inline `{key: value}` objects for company entries — with no
third-party dependencies, matching the rest of this repository.

Everything personal about a Radar setup lives in that file: target
geography, work authorization, role families, the company universe. Nothing
here hardcodes a location or a job title.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_FILENAME = "radar.config.yml"

_INLINE = re.compile(r"^\s*-\s*\{(?P<body>.*)\}\s*$")
_KV = re.compile(r"(\w+)\s*:\s*([^,}]+)")


class ConfigError(Exception):
    """Raised when the config is missing or malformed. Message is user-facing."""


def _strip(line: str) -> str:
    """Drop a trailing comment that is not inside quotes or braces."""
    if "#" not in line:
        return line.rstrip()
    if line.lstrip().startswith("#"):
        return ""
    # Only strip comments that follow whitespace, so "C#" survives.
    return re.split(r"\s+#", line, maxsplit=1)[0].rstrip()


def parse_yaml_subset(text: str) -> dict:
    """Parse `key:` / nested `key:` / `- item` / `- {k: v}` into dicts and lists.

    Recursive descent over indentation. A bare `key:` becomes a list if its
    first child is a `- item`, otherwise a mapping — decided by looking at the
    child rather than guessed up front.
    """
    lines = []
    for raw in text.splitlines():
        line = _strip(raw)
        if not line.strip():
            continue
        lines.append((len(line) - len(line.lstrip()), line.strip()))

    def parse_block(index: int, indent: int):
        """Return (value, next_index) for the block starting at `index`."""
        if index >= len(lines):
            return {}, index
        if lines[index][1].startswith("- "):
            items = []
            while index < len(lines) and lines[index][0] >= indent and lines[index][1].startswith("- "):
                if lines[index][0] != indent:
                    raise ConfigError(f"inconsistent list indent near {lines[index][1][:50]!r}")
                body = lines[index][1][2:].strip()
                inline = _INLINE.match(lines[index][1])
                if inline:
                    items.append({k: v.strip() for k, v in _KV.findall(inline.group("body"))})
                    index += 1
                elif body.endswith(":") or (":" in body and index + 1 < len(lines)
                                            and lines[index + 1][0] > indent):
                    # A list item that itself opens a mapping (a role family).
                    key, _, rest = body.partition(":")
                    entry = {}
                    if rest.strip():
                        entry[key.strip()] = rest.strip()
                    index += 1
                    while index < len(lines) and lines[index][0] > indent:
                        sub_key, _, sub_rest = lines[index][1].partition(":")
                        sub_indent = lines[index][0]
                        if sub_rest.strip():
                            entry[sub_key.strip()] = sub_rest.strip()
                            index += 1
                        else:
                            index += 1
                            value, index = parse_block(index, _next_indent(lines, index, sub_indent))
                            entry[sub_key.strip()] = value
                    items.append(entry)
                else:
                    items.append(body)
                    index += 1
            return items, index

        mapping = {}
        while index < len(lines) and lines[index][0] >= indent:
            if lines[index][0] > indent:
                raise ConfigError(f"unexpected indent near {lines[index][1][:50]!r}")
            stripped = lines[index][1]
            if ":" not in stripped:
                raise ConfigError(f"expected 'key:' but got {stripped[:60]!r}")
            key, _, rest = stripped.partition(":")
            index += 1
            if rest.strip():
                mapping[key.strip()] = rest.strip()
            else:
                value, index = parse_block(index, _next_indent(lines, index, indent))
                mapping[key.strip()] = value
        return mapping, index

    value, _ = parse_block(0, lines[0][0] if lines else 0)
    return value if isinstance(value, dict) else {}


def _next_indent(lines, index: int, parent_indent: int) -> int:
    """Indent of the child block starting at `index`, or parent+1 if empty."""
    if index < len(lines) and lines[index][0] > parent_indent:
        return lines[index][0]
    return parent_indent + 1


@dataclass
class RoleFamily:
    name: str
    resume_baseline: str
    titles: list[str] = field(default_factory=list)
    guarded_titles: list[str] = field(default_factory=list)
    requires_context: list[str] = field(default_factory=list)


@dataclass
class RadarConfig:
    work_authorization: list[str]
    remote_scope: list[str]
    home_metro: list[str]
    relocation_metros: list[str]
    international: list[str]
    families: list[RoleFamily]
    exclude_titles: list[str]
    companies: list[dict]
    models: list[str]
    context_files: list[str]
    limit: int
    time_budget: float
    # Optional `scoring.evidence` block. Absent means the attribution gate is
    # off and model scoring behaves exactly as it did before the gate existed.
    evidence: dict = field(default_factory=dict)

    def baseline_for(self, family_name: str) -> str:
        for family in self.families:
            if family.name == family_name:
                return family.resume_baseline
        return ""


def _as_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if not isinstance(v, dict)]
    return [str(value)]


def load_config(repo_root: Path) -> RadarConfig:
    path = Path(repo_root) / CONFIG_FILENAME
    if not path.exists():
        raise ConfigError(
            f"{CONFIG_FILENAME} not found at {path}. Copy the one in the repository "
            "root and edit it for your search."
        )
    data = parse_yaml_subset(path.read_text(encoding="utf-8"))

    locations = data.get("locations") or {}
    if not isinstance(locations, dict):
        raise ConfigError("`locations:` must contain named keyword lists")

    families = []
    for entry in data.get("role_families") or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not name:
            raise ConfigError("every role family needs a `name`")
        families.append(RoleFamily(
            name=name,
            resume_baseline=str(entry.get("resume_baseline", "")),
            titles=_as_list(entry.get("titles")),
            guarded_titles=_as_list(entry.get("guarded_titles")),
            requires_context=_as_list(entry.get("requires_context")),
        ))
    if not families:
        raise ConfigError("no `role_families:` defined — Radar would match nothing")

    companies = [c for c in (data.get("companies") or []) if isinstance(c, dict)]
    if not companies:
        raise ConfigError("no `companies:` defined — Radar would have nothing to scan")

    scoring = data.get("scoring") or {}
    if not isinstance(scoring, dict):
        scoring = {}

    return RadarConfig(
        work_authorization=_as_list(data.get("work_authorization")),
        remote_scope=_as_list(locations.get("remote_scope")),
        home_metro=_as_list(locations.get("home_metro")),
        relocation_metros=_as_list(locations.get("relocation_metros")),
        international=_as_list(locations.get("international")),
        families=families,
        exclude_titles=_as_list(data.get("exclude_titles")),
        companies=companies,
        models=_as_list(scoring.get("models")),
        context_files=_as_list(scoring.get("context_files")),
        evidence=scoring.get("evidence") if isinstance(scoring.get("evidence"), dict) else {},
        limit=int(scoring.get("limit", 40) or 40),
        time_budget=float(scoring.get("time_budget", 900) or 900),
    )


def enabled_companies(config: RadarConfig) -> list[dict]:
    out = []
    for entry in config.companies:
        if str(entry.get("enabled", "true")).strip().lower() != "true":
            continue
        if not entry.get("name") or not entry.get("ats") or not entry.get("slug"):
            raise ConfigError(f"company entry needs name, ats, and slug: {entry}")
        out.append(entry)
    return out
