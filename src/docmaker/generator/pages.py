"""Stable page names shared by the renderer and the incremental cache."""

import hashlib
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote

from docmaker.config import OutputConfig

_RESERVED = re.compile(r'[\x00-\x1f<>:"/\\|?*%]')
_DEVICE_NAME = re.compile(r"(?:CON|PRN|AUX|NUL|COM\d|LPT\d)$", re.IGNORECASE)


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _suffix(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]


def package_component(name: str) -> str:
    """Make one package segment portable while keeping the original label in metadata."""
    if not name:
        return "%empty"
    part = _RESERVED.sub(lambda match: quote(match[0], safe=""), name)
    if _DEVICE_NAME.fullmatch(part):
        part = f"%{ord(part[0]):02X}" + part[1:]
    tail = len(part) - len(part.rstrip(" ."))
    if tail:
        part = part[:-tail] + "".join(f"%{ord(c):02X}" for c in part[-tail:])
    return part


def default_page(source: Path, mirror: bool) -> Path:
    name = source.stem + ".md"
    return source.parent / name if mirror else Path(name)


def distinct_page(source: Path, mirror: bool) -> Path:
    """A source-derived name independent of traversal order and the checkout folder."""
    name = f"Source - {source.name[:60]} - {_suffix(source.as_posix())}.md"
    return source.parent / name if mirror else Path(name)


class PageNames:
    def __init__(self, sources: Iterable[Path], config: OutputConfig):
        self.mirror = config.mirror_source_structure
        proposed = {source: default_page(source, self.mirror) for source in sources}
        counts = Counter(_key(page.as_posix()) for page in proposed.values())
        stems = Counter(_key(source.stem) for source in proposed)
        self._ambiguous = {stem for stem, count in stems.items() if count > 1}
        self.paths: dict[Path, Path] = {}
        used: set[str] = set()
        for source, page in proposed.items():
            key = _key(page.as_posix())
            stem = _key(page.stem)
            if (
                counts[key] > 1
                or stem.startswith("source - ")
                or (config.generate_index and key in {"index.md", "endpoints.md"})
                or (config.generate_moc and stem.startswith("moc - "))
            ):
                page = distinct_page(source, self.mirror)
                key = _key(page.as_posix())
            if key in used:
                raise ValueError(f"Two sources would overwrite {page}")
            self.paths[source] = page
            used.add(key)

    def page(self, source: Path) -> Path:
        if source in self.paths:
            return self.paths[source]
        return default_page(source, self.mirror)

    def needs_path(self, source: Path) -> bool:
        return _key(source.stem) in self._ambiguous or self.page(source).stem != source.stem


def package_pages(packages: Iterable[str]) -> dict[str, str]:
    """Package links use short names except when several packages share a leaf."""
    leaves = {pkg: package_component(pkg.rsplit(".", 1)[-1] if pkg else "root") for pkg in packages}
    counts = Counter(_key(leaf) for leaf in leaves.values())
    names = {}
    used: set[str] = set()
    for pkg, leaf in sorted(leaves.items()):
        suffix = f" - {_suffix(pkg)}" if counts[_key(leaf)] > 1 else ""
        name = f"MOC - {leaf}{suffix}"
        if _key(name) in used:
            raise ValueError(f"Two packages would overwrite {name}.md")
        names[pkg] = name
        used.add(_key(name))
    return names
