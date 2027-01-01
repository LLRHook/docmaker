"""File crawler for traversing repositories and identifying source files."""

from __future__ import annotations

import hashlib
import logging
import os
import stat
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING

import pathspec

from docmaker.config import DocmakerConfig
from docmaker.models import FileCategory, Language, SourceFile

if TYPE_CHECKING:
    from docmaker.cache import CacheManager


logger = logging.getLogger(__name__)


class FileCrawler:
    """Crawls a repository and identifies relevant source files."""

    def __init__(self, config: DocmakerConfig):
        self.config = config
        self.source_dir = config.source_dir.resolve()
        self._include_extensions = frozenset(
            ext.lower() for ext in config.crawler.include_extensions
        )
        self._gitignore_spec: pathspec.PathSpec | None = None
        self._custom_spec: pathspec.PathSpec | None = None
        self.unavailable: set[Path] = set()
        self._load_ignore_patterns()

    def _load_ignore_patterns(self) -> None:
        """Load .gitignore and custom ignore patterns."""
        patterns: list[str] = []

        if self.config.crawler.respect_gitignore:
            gitignore_path = self.source_dir / ".gitignore"
            if gitignore_path.exists():
                with open(gitignore_path, encoding="utf-8", errors="replace") as f:
                    patterns.extend(
                        line.strip() for line in f if line.strip() and not line.startswith("#")
                    )

        always_ignore = [
            ".git",
            ".git/**",
            "node_modules",
            "node_modules/**",
            "__pycache__",
            "__pycache__/**",
            "*.pyc",
            ".idea",
            ".idea/**",
            ".vscode",
            ".vscode/**",
            "target",
            "target/**",
            "build",
            "build/**",
            "dist",
            "dist/**",
            ".gradle",
            ".gradle/**",
            "*.class",
            "*.jar",
            "*.war",
        ]
        patterns.extend(always_ignore)

        if patterns:
            self._gitignore_spec = pathspec.PathSpec.from_lines("gitignore", patterns)

        if self.config.crawler.custom_ignore_patterns:
            self._custom_spec = pathspec.PathSpec.from_lines(
                "gitignore", self.config.crawler.custom_ignore_patterns
            )

    def _ignored(self, relative: Path, *, directory: bool = False) -> bool:
        name = relative.as_posix()
        for spec in (self._gitignore_spec, self._custom_spec):
            if spec and (spec.match_file(name) or (directory and spec.match_file(name + "/"))):
                return True
        return False

    def _skip(self, relative: Path, error: Exception) -> None:
        self.unavailable.add(relative)
        logger.warning("Skipping unavailable source file %s: %s", relative, error)

    def _entries(self) -> Iterator[tuple[Path, Path, os.stat_result]]:
        """Read one directory at a time and reuse its file metadata when available."""
        remaining = [Path()]
        while remaining:
            parent = remaining.pop()
            # A failed directory scan must not turn every missing child into a deletion.
            with os.scandir(self.source_dir / parent) as scan:
                entries = sorted(scan, key=lambda e: e.name)
            children: list[Path] = []
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    relative = parent / entry.name
                    if self._ignored(relative, directory=True):
                        continue
                    if os.name == "nt":
                        info = entry.stat(follow_symlinks=False)
                        if getattr(info, "st_reparse_tag", 0) == stat.IO_REPARSE_TAG_MOUNT_POINT:
                            continue
                    children.append(relative)
                    continue

                relative = parent / entry.name
                if relative.suffix.lower() not in self._include_extensions or self._ignored(
                    relative
                ):
                    continue

                path = Path(entry.path)
                try:
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISLNK(info.st_mode):
                        target = path.resolve(strict=True)
                        if not target.is_relative_to(self.source_dir):
                            continue
                        if self._ignored(target.relative_to(self.source_dir)):
                            continue
                        info = target.stat()
                    if stat.S_ISREG(info.st_mode):
                        yield path, relative, info
                except (OSError, RuntimeError) as exc:
                    self._skip(relative, exc)
            remaining.extend(reversed(children))

    def _compute_hash(self, path: Path) -> str:
        """Compute SHA256 hash of file contents."""
        sha256 = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                sha256.update(chunk)
        return sha256.hexdigest()

    def _read_header(self, path: Path, num_lines: int) -> str:
        """Read the first N lines of a file for classification."""
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(islice(f, num_lines))

    def _categorize_by_path(self, path: Path) -> FileCategory:
        """Quick categorization based on file path patterns."""
        path_str = "/" + str(path).lower().replace("\\", "/").lstrip("/")

        test_patterns = [
            "/test/",
            "/tests/",
            "/__tests__/",
            "/spec/",
            ".test.",
            ".spec.",
            "_test.",
            "_spec.",
            "test_",
        ]
        if any(pattern in path_str for pattern in test_patterns):
            return FileCategory.TEST

        config_patterns = [
            "config",
            "configuration",
            "settings",
            "properties",
            "application.yml",
            "application.yaml",
            "application.properties",
            ".env",
            "pom.xml",
            "build.gradle",
            "package.json",
            "tsconfig.json",
        ]
        if any(pattern in path_str for pattern in config_patterns):
            return FileCategory.CONFIG

        frontend_patterns = [
            "/frontend/",
            "/web/",
            "/ui/",
            "/client/",
            "/components/",
            "/pages/",
            "/views/",
            ".tsx",
            ".jsx",
            ".vue",
            ".svelte",
        ]
        if any(pattern in path_str for pattern in frontend_patterns):
            return FileCategory.FRONTEND

        backend_patterns = [
            "/backend/",
            "/server/",
            "/api/",
            "/service/",
            "/controller/",
            "/repository/",
            "/domain/",
            "/entity/",
            "/model/",
            "controller.java",
            "service.java",
            "repository.java",
        ]
        if any(pattern in path_str for pattern in backend_patterns):
            return FileCategory.BACKEND

        return FileCategory.UNKNOWN

    def crawl(self, cache: CacheManager | None = None) -> list[SourceFile]:
        """Crawl the source directory and return a list of relevant files.

        When *cache* is supplied, files whose size and mtime match a trusted
        cache entry reuse the cached content hash and category without
        re-reading file contents from disk.
        """
        files: list[SourceFile] = []
        max_size = self.config.crawler.max_file_size_kb * 1024

        self.unavailable.clear()
        for file_path, relative_path, info in self._entries():
            size_bytes = info.st_size
            if size_bytes > max_size:
                continue
            mtime_ns = info.st_mtime_ns
            cached = (
                cache.can_trust_stat(relative_path, size_bytes, mtime_ns)
                if cache is not None
                else None
            )
            header_content = ""
            if cached is not None:
                file_hash = cached.hash
                try:
                    category = FileCategory(cached.category)
                except ValueError:
                    category = self._categorize_by_path(relative_path)
            else:
                category = self._categorize_by_path(relative_path)
                try:
                    file_hash = self._compute_hash(file_path)
                    if self.config.llm.enabled and category == FileCategory.UNKNOWN:
                        header_content = self._read_header(
                            file_path, self.config.crawler.header_lines_for_classification
                        )
                except OSError as exc:
                    self._skip(relative_path, exc)
                    continue

            files.append(
                SourceFile(
                    path=file_path,
                    relative_path=relative_path,
                    language=Language.from_extension(file_path.suffix),
                    category=category,
                    size_bytes=size_bytes,
                    hash=file_hash,
                    header_content=header_content,
                    mtime_ns=mtime_ns,
                )
            )

        return files
