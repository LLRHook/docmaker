"""Build an offline map of explicit imports from an existing Docmaker cache."""

from __future__ import annotations

import json
from collections import defaultdict
from importlib.resources import files
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from docmaker.cache import CacheData


def _relative(path: str) -> str:
    path = path.replace("\\", "/")
    if (
        not path
        or PureWindowsPath(path).anchor
        or ".." in PurePosixPath(path).parts
        or any(ord(c) < 32 for c in path)
    ):
        raise ValueError("Rebuild this cache with relative source paths before exporting.")
    return path


def _names(symbols: dict[str, Any]) -> list[str]:
    return sorted(
        {
            item["name"]
            for key in ("classes", "functions")
            for item in symbols.get(key, [])
            if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]
        }
    )


def import_index(cache: CacheData) -> dict[str, Any]:
    """Match a qualified name only if exactly one indexed file defines it.

    Keep one edge per pair, recording the first matching import and the number
    of other statements on that edge. Source and summary text stay in the cache.
    """
    definitions: dict[tuple[str, str], set[int]] = defaultdict(set)
    records = []
    pending = []
    for entry in sorted(cache.entries.values(), key=lambda value: value.relative_path):
        symbols = entry.symbols
        if symbols is None:
            continue
        language = entry.language
        names = _names(symbols)
        position = len(records)
        package = symbols.get("package")
        if isinstance(package, str) and package:
            for name in names:
                definitions[language, f"{package}.{name}"].add(position)
        records.append(
            {
                "path": _relative(entry.relative_path),
                "language": language,
                "names": names,
                "unmatched": 0,
                "ambiguous": 0,
            }
        )
        pending.append(symbols.get("imports", []))

    if not records:
        raise ValueError("No parsed files in this cache. Run docmaker generate first.")

    links: list[dict[str, Any]] = []
    for src, imports in enumerate(pending):
        record = records[src]
        pairs: dict[int, dict[str, Any]] = {}
        for item in imports:
            module = item.get("module") if isinstance(item, dict) else None
            if not isinstance(module, str) or item.get("is_wildcard") or "." not in module:
                record["unmatched"] += 1
                continue
            matches = definitions.get((record["language"], module))
            if not matches:
                record["unmatched"] += 1
                continue
            if len(matches) > 1:
                record["ambiguous"] += 1
                continue
            dst = next(iter(matches))
            if dst == src:
                continue
            if dst in pairs:
                pairs[dst]["count"] += 1
                continue
            line = item.get("line_number")
            pairs[dst] = {
                "from": src,
                "to": dst,
                "line": line if type(line) is int and line > 0 else None,
                "name": module.rsplit(".", 1)[-1],
                "count": 1,
            }
        links.extend(pairs.values())

    return {"files": records, "links": links, "omitted": len(cache.entries) - len(records)}


def render_impact(cache: CacheData) -> str:
    """Produce one offline document. Never reparse source code or read the vault."""
    data = json.dumps(import_index(cache), ensure_ascii=False, separators=(",", ":"))
    parts = files("docmaker").joinpath("templates")
    template = parts.joinpath("impact.html").read_text(encoding="utf-8")
    style = parts.joinpath("impact.css").read_text(encoding="utf-8")
    script = parts.joinpath("impact.js").read_text(encoding="utf-8")
    return (
        template.replace("/* STYLE */", style)
        .replace("/* SCRIPT */", script)
        .replace("<!-- DATA -->", data.replace("<", r"\u003c"))
    )
