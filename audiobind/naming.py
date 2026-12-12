"""Optional path templates for new publications."""

from __future__ import annotations

import re
import string
from pathlib import Path

from .util import safe_name

FIELDS = frozenset({"author", "author_sort", "series", "number", "number_padded", "title", "narrator"})
OPTIONAL = re.compile(r"\[([^\[\]]+)\]")
FORMATTER = string.Formatter()
DEFAULT_FOLDER = "{author}/[{series}/][{number} - ]{title}"
DEFAULT_FILE = "{title}"


def validate(template: str, *, filename: bool = False) -> str:
    template = str(template or "").strip()
    if not template or len(template) > 400 or template.startswith(("/", "\\")):
        raise ValueError("Enter a relative pattern of at most 400 characters")
    if "\\" in template or any(ord(c) < 32 for c in template):
        raise ValueError("Backslashes and control characters are not allowed")
    remaining = OPTIONAL.sub("", template)
    if "[" in remaining or "]" in remaining:
        raise ValueError("Optional sections must use matching brackets and cannot be nested")
    if filename and "/" in template:
        raise ValueError("The filename pattern cannot contain folders")
    try:
        for _, field, spec, conversion in FORMATTER.parse(OPTIONAL.sub(lambda m: m.group(1), template)):
            if field is not None and (field not in FIELDS or spec or conversion):
                raise ValueError(f"Unknown or unsupported field: {field}")
        for section in OPTIONAL.findall(template):
            if not any(field for _, field, _, _ in FORMATTER.parse(section)):
                raise ValueError("An optional section must contain a field")
    except ValueError as exc:
        raise ValueError(f"Invalid pattern: {exc}") from exc
    return template


def author_sort_name(author: str) -> str:
    author = " ".join(str(author or "").split())
    if not author or "," in author:
        return author
    parts = author.rsplit(" ", 1)
    return f"{parts[1]}, {parts[0]}" if len(parts) == 2 else author


def render(folder: str, filename: str, values: dict[str, str], root: Path, ext: str) -> Path:
    folder, filename = validate(folder), validate(filename, filename=True)
    values = {key: str(values.get(key) or "").strip() for key in FIELDS}
    values["author"] = values["author"] or "Unknown"
    values["author_sort"] = values["author_sort"] or author_sort_name(values["author"])
    values["title"] = values["title"] or "Unknown"
    number = values["number"]
    if number and re.fullmatch(r"\d+(?:\.\d+)?", number):
        whole, dot, fraction = number.partition(".")
        values["number_padded"] = whole.zfill(2) + (dot + fraction if dot else "")
    else:
        values["number_padded"] = number
    clean = {key: safe_name(value, fallback="") if value else "" for key, value in values.items()}

    def expand(template: str) -> str:
        def section(match):
            fields = [field for _, field, _, _ in FORMATTER.parse(match.group(1)) if field]
            return match.group(1) if all(clean[field] for field in fields) else ""
        return OPTIONAL.sub(section, template).format_map(clean)

    parts = expand(folder).split("/")
    if any(not part or part in (".", "..") for part in parts):
        raise ValueError("The folder pattern produced an empty or unsafe folder")
    parts = [safe_name(part, fallback="") for part in parts]
    if any(not part for part in parts):
        raise ValueError("The folder pattern produced an empty or unsafe folder")
    name = safe_name(expand(filename), fallback="")
    if not name or name in (".", ".."):
        raise ValueError("The filename pattern produced an empty name")
    if not re.fullmatch(r"[a-z0-9]{1,8}", ext):
        raise ValueError("Invalid file extension")
    target = root.joinpath(*parts, f"{name}.{ext}")
    resolved_root = root.resolve()
    if resolved_root not in target.resolve().parents:
        raise ValueError("The pattern would write outside the output folder")
    return target
