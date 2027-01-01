"""Cache management for incremental updates."""

import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from docmaker.models import FileSymbols, SourceFile

# Guard window (50 ms) to avoid trusting coarse filesystem mtimes written in the
# same timer tick as cache persistence (racy-mtime protection).
_RACY_MTIME_GUARD_NS = 50_000_000


def _is_int(value: Any) -> bool:
    """Return True if value is an int and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def _normalize_key(relative_path: Path | str) -> str:
    """Normalize a relative path to a portable POSIX cache key."""
    if isinstance(relative_path, Path):
        return relative_path.as_posix()
    return relative_path.replace("\\", "/")


@dataclass
class CacheEntry:
    """Represents a cached file entry."""

    relative_path: str
    hash: str
    language: str
    category: str
    size_bytes: int
    last_processed: str
    mtime_ns: int = 0
    output_path: str | None = None
    symbols: dict[str, Any] | None = None


@dataclass
class CacheData:
    """The complete cache structure."""

    version: str = "2.0"
    last_run: str = ""
    saved_at_ns: int = 0
    output_signature: str = ""
    moc_paths: list[str] = field(default_factory=list)
    entries: dict[str, CacheEntry] | None = None
    overview_hashes: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if self.entries is None:
            self.entries = {}


class CacheManager:
    """Manages the file and symbol cache for incremental updates."""

    def __init__(self, cache_path: Path):
        self.cache_path = cache_path
        self._cache: CacheData | None = None

    def load(self) -> CacheData:
        """Load the cache from disk (compatible with v1.0 and v2.0 formats)."""
        if self._cache is not None:
            return self._cache

        if not self.cache_path.exists():
            self._cache = CacheData()
            return self._cache

        try:
            with open(self.cache_path, encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, dict):
                raise ValueError("Cache root must be a JSON object")

            raw_entries = data.get("entries", {})
            if not isinstance(raw_entries, dict):
                raise ValueError("Cache entries must be a JSON object")

            entries: dict[str, CacheEntry] = {}
            for path, entry_data in raw_entries.items():
                if not isinstance(path, str) or not isinstance(entry_data, dict):
                    raise ValueError("Cache entry must be a JSON object")

                raw_rel = entry_data.get("relative_path", path)
                file_hash = entry_data["hash"]
                language = entry_data["language"]
                category = entry_data["category"]
                size_bytes = entry_data["size_bytes"]
                last_processed = entry_data["last_processed"]

                if not (
                    isinstance(raw_rel, str)
                    and isinstance(file_hash, str)
                    and isinstance(language, str)
                    and isinstance(category, str)
                    and _is_int(size_bytes)
                    and isinstance(last_processed, str)
                ):
                    raise TypeError("Malformed cache entry field types")

                raw_mtime = entry_data.get("mtime_ns", 0)
                mtime_ns = raw_mtime if _is_int(raw_mtime) else 0

                raw_output_path = entry_data.get("output_path")
                output_path = raw_output_path if isinstance(raw_output_path, str) else None

                raw_symbols = entry_data.get("symbols")
                symbols = raw_symbols if isinstance(raw_symbols, dict) else None

                norm_key = _normalize_key(raw_rel)
                entries[norm_key] = CacheEntry(
                    relative_path=norm_key,
                    hash=file_hash,
                    language=language,
                    category=category,
                    size_bytes=size_bytes,
                    last_processed=last_processed,
                    mtime_ns=mtime_ns,
                    output_path=output_path,
                    symbols=symbols,
                )

            raw_version = data.get("version", "1.0")
            raw_last_run = data.get("last_run", "")
            raw_saved_at_ns = data.get("saved_at_ns", 0)
            raw_output_sig = data.get("output_signature", "")
            raw_moc_paths = data.get("moc_paths", [])
            raw_overviews = data.get("overview_hashes", {})

            moc_paths = (
                [p for p in raw_moc_paths if isinstance(p, str)]
                if isinstance(raw_moc_paths, list)
                else []
            )

            self._cache = CacheData(
                version=raw_version if isinstance(raw_version, str) else "1.0",
                last_run=raw_last_run if isinstance(raw_last_run, str) else "",
                saved_at_ns=raw_saved_at_ns if _is_int(raw_saved_at_ns) else 0,
                output_signature=raw_output_sig if isinstance(raw_output_sig, str) else "",
                moc_paths=moc_paths,
                entries=entries,
                overview_hashes={
                    name: digest
                    for name, digest in raw_overviews.items()
                    if isinstance(digest, str)
                    and (
                        name in ("index.md", "endpoints.md") or Path(name).name.startswith("MOC - ")
                    )
                }
                if isinstance(raw_overviews, dict)
                else {},
            )
        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
            KeyError,
            TypeError,
            ValueError,
            AttributeError,
            OSError,
        ):
            self._cache = CacheData()

        return self._cache

    def save(self) -> None:
        """Atomically save the cache to disk."""
        if self._cache is None:
            return

        self._cache.version = "2.0"
        self._cache.last_run = datetime.now().isoformat()
        self._cache.saved_at_ns = time.time_ns()

        data = {
            "version": self._cache.version,
            "last_run": self._cache.last_run,
            "saved_at_ns": self._cache.saved_at_ns,
            "output_signature": self._cache.output_signature,
            "moc_paths": list(self._cache.moc_paths),
            "overview_hashes": self._cache.overview_hashes,
            "entries": {path: asdict(entry) for path, entry in self._cache.entries.items()},
        }

        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.cache_path.parent,
                prefix=f".{self.cache_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                json.dump(data, tmp, separators=(",", ":"))
                tmp_path = Path(tmp.name)
            os.replace(tmp_path, self.cache_path)
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def get_entry(self, relative_path: Path | str) -> CacheEntry | None:
        """Get the cached entry for a relative path, if any."""
        cache = self.load()
        return cache.entries.get(_normalize_key(relative_path))

    def can_trust_stat(
        self, relative_path: Path | str, size_bytes: int, mtime_ns: int
    ) -> CacheEntry | None:
        """Return cached entry if stat metadata proves the file is unchanged.

        Uses a racy-mtime guard so files modified in the same filesystem tick
        as cache persistence fall back to content hashing.
        """
        cache = self.load()
        if cache.saved_at_ns <= 0:
            return None

        entry = cache.entries.get(_normalize_key(relative_path))
        if entry is None or entry.mtime_ns <= 0:
            return None

        if entry.size_bytes != size_bytes or entry.mtime_ns != mtime_ns:
            return None

        if (cache.saved_at_ns - mtime_ns) <= _RACY_MTIME_GUARD_NS:
            return None

        return entry

    def is_file_changed(self, file: SourceFile) -> bool:
        """Check if a file has changed since last processing."""
        cache = self.load()
        path_key = _normalize_key(file.relative_path)

        if path_key not in cache.entries:
            return True

        cached = cache.entries[path_key]
        return cached.hash != file.hash

    def update_file(
        self,
        file: SourceFile,
        symbols: FileSymbols | None = None,
        output_path: Path | None = None,
    ) -> None:
        """Update the cache entry for a file."""
        cache = self.load()
        path_key = _normalize_key(file.relative_path)
        existing = cache.entries.get(path_key)

        symbols_dict = symbols.to_dict() if symbols is not None else None
        out_path_str = _normalize_key(output_path) if output_path is not None else None
        if symbols_dict is None and existing is not None and existing.hash == file.hash:
            symbols_dict = existing.symbols
        if out_path_str is None and existing is not None and existing.hash == file.hash:
            out_path_str = existing.output_path

        cache.entries[path_key] = CacheEntry(
            relative_path=path_key,
            hash=file.hash,
            language=file.language.value,
            category=file.category.value,
            size_bytes=file.size_bytes,
            last_processed=datetime.now().isoformat(),
            mtime_ns=file.mtime_ns,
            output_path=out_path_str,
            symbols=symbols_dict,
        )

    def get_cached_symbols(self, file: SourceFile) -> FileSymbols | None:
        """Restore cached FileSymbols for an unchanged file, or None if unavailable."""
        entry = self.get_entry(file.relative_path)
        if entry is None or not isinstance(entry.symbols, dict) or entry.hash != file.hash:
            return None

        try:
            return FileSymbols.from_dict(entry.symbols, file)
        except (KeyError, ValueError, TypeError, AttributeError):
            return None

    def get_output_path(self, relative_path: Path | str) -> str | None:
        """Get the cached relative output markdown path for a source file."""
        entry = self.get_entry(relative_path)
        return entry.output_path if entry else None

    def set_output_metadata(self, output_signature: str, moc_paths: list[str]) -> None:
        """Record output configuration signature and generated MOC paths."""
        cache = self.load()
        cache.output_signature = output_signature
        cache.moc_paths = list(moc_paths)

    def remove_file(self, relative_path: Path | str) -> None:
        """Remove a file from the cache."""
        cache = self.load()
        path_key = _normalize_key(relative_path)
        cache.entries.pop(path_key, None)

    def get_changed_files(self, files: list[SourceFile]) -> list[SourceFile]:
        """Filter to only files that have changed since last run."""
        return [f for f in files if self.is_file_changed(f)]

    def get_deleted_files(self, current_files: list[SourceFile]) -> list[str]:
        """Get files that were in cache but no longer exist."""
        cache = self.load()
        current_paths = {_normalize_key(f.relative_path) for f in current_files}
        return [path for path in cache.entries.keys() if path not in current_paths]

    def clear(self) -> None:
        """Clear the entire cache."""
        self._cache = CacheData()
        if self.cache_path.exists():
            self.cache_path.unlink()
