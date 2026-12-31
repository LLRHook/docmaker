"""Base parser interface."""

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from docmaker.models import FileSymbols, Language, SourceFile


class BaseParser(ABC):
    """Abstract base class for language-specific parsers."""

    @property
    @abstractmethod
    def language(self) -> Language:
        """The language this parser handles."""
        pass

    @abstractmethod
    def parse(self, file: SourceFile) -> FileSymbols:
        """Parse a source file and extract symbols."""
        pass

    @abstractmethod
    def can_parse(self, file: SourceFile) -> bool:
        """Check if this parser can handle the given file."""
        pass

    def read_file_content(self, path: Path) -> str:
        """Read the content of a file."""
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()

    def read_file_bytes(self, path: Path) -> bytes:
        """Read normalized UTF-8 bytes suitable for Tree-sitter byte offsets."""
        return self.read_file_content(path).encode("utf-8")

    def _get_node_text(self, node: Any, content: bytes | str) -> str:
        """Extract UTF-8 node text using Tree-sitter byte offsets."""
        if isinstance(content, bytes):
            return content[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
        return content.encode("utf-8")[node.start_byte : node.end_byte].decode(
            "utf-8", errors="replace"
        )

    def get_line_content(self, content: str, start_line: int, end_line: int) -> str:
        """Extract lines from content."""
        lines = content.splitlines()
        start_idx = max(0, start_line - 1)
        end_idx = min(len(lines), end_line)
        return "\n".join(lines[start_idx:end_idx])
