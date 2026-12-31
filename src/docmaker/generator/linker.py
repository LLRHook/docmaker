"""Import resolver and linker for creating WikiLinks."""

import logging
from pathlib import Path

from docmaker.models import FileSymbols, ImportDef, SymbolTable

logger = logging.getLogger(__name__)


class ImportLinker:
    """Resolves imports and creates links between symbols."""

    def __init__(self, symbol_table: SymbolTable):
        self.symbol_table = symbol_table
        self._import_cache: dict[str, Path | None] = {}
        self._indexed_revision: int = -1
        self._class_names: set[str] = set()
        self._dotted_short_names: set[str] = set()
        self._usages_by_class: dict[str, list[tuple[str, str]]] = {}
        self._file_import_index: dict[
            int, tuple[int, dict[str, tuple[str, int]], list[tuple[str, int]]]
        ] = {}
        self._resolve_type_cache: dict[tuple[int, str], str | None] = {}

    def _ensure_indexes(self) -> None:
        """Build or refresh O(1) lookup indexes when the symbol table changes."""
        revision = getattr(self.symbol_table, "_revision", None)
        if revision is None:
            revision = len(self.symbol_table.files) * 1_000_003 + len(self.symbol_table.class_index)

        if self._indexed_revision == revision:
            return

        class_names: set[str] = set()
        dotted_short_names: set[str] = set()
        for fqn, cls in self.symbol_table.class_index.items():
            class_names.add(cls.name)
            if "." in fqn:
                dotted_short_names.add(fqn.rsplit(".", 1)[1])

        usages_by_class: dict[str, list[tuple[str, str]]] = {}
        for file_symbols in self.symbol_table.files.values():
            if not file_symbols.classes:
                continue
            first_class_name = file_symbols.classes[0].name
            for imp in file_symbols.imports:
                if "." in imp.module:
                    short_name = imp.module.rsplit(".", 1)[1]
                    usages_by_class.setdefault(short_name, []).append((first_class_name, "imports"))

        self._class_names = class_names
        self._dotted_short_names = dotted_short_names
        self._usages_by_class = usages_by_class
        self._import_cache.clear()
        self._file_import_index.clear()
        self._resolve_type_cache.clear()
        self._indexed_revision = revision

    def _get_file_import_lookup(
        self, file_symbols: FileSymbols
    ) -> tuple[dict[str, tuple[str, int]], list[tuple[str, int]]]:
        """Return cached (short_name -> (module, idx), wildcards) for a file."""
        file_key = id(file_symbols)
        import_count = len(file_symbols.imports)
        cached = self._file_import_index.get(file_key)
        if cached is not None and cached[0] == import_count:
            return cached[1], cached[2]

        exact_map: dict[str, tuple[str, int]] = {}
        wildcards: list[tuple[str, int]] = []
        for idx, imp in enumerate(file_symbols.imports):
            if "." in imp.module:
                short_name = imp.module.rsplit(".", 1)[1]
                if short_name not in exact_map:
                    exact_map[short_name] = (imp.module, idx)
            if imp.is_wildcard:
                wildcards.append((imp.module, idx))

        self._file_import_index[file_key] = (import_count, exact_map, wildcards)
        return exact_map, wildcards

    def has_dotted_class_name(self, class_name: str) -> bool:
        """Check in O(1) if any FQN in the symbol table ends with '.{class_name}'."""
        self._ensure_indexes()
        return class_name in self._dotted_short_names

    def resolve_import(self, import_def: ImportDef) -> Path | None:
        """Resolve an import to a file path."""
        self._ensure_indexes()
        if import_def.module in self._import_cache:
            return self._import_cache[import_def.module]

        cls = self.symbol_table.class_index.get(import_def.module)
        if cls:
            self._import_cache[import_def.module] = cls.file_path
            return cls.file_path

        self._import_cache[import_def.module] = None
        return None

    def resolve_type(self, type_name: str, file_symbols: FileSymbols) -> str | None:
        """Resolve a type name to a fully qualified name using file imports."""
        if not type_name:
            return None

        self._ensure_indexes()
        base_type = type_name.split("<")[0].split("[")[0].strip()
        if not base_type:
            return None

        cache_key = (id(file_symbols), base_type)
        if cache_key in self._resolve_type_cache:
            return self._resolve_type_cache[cache_key]

        resolved: str | None = None
        if base_type in self.symbol_table.class_index:
            resolved = base_type
        elif "." not in base_type:
            exact_map, wildcards = self._get_file_import_lookup(file_symbols)
            exact_entry = exact_map.get(base_type)
            exact_idx = exact_entry[1] if exact_entry is not None else len(file_symbols.imports)

            for wildcard_mod, wc_idx in wildcards:
                if wc_idx > exact_idx:
                    break
                potential_fqn = wildcard_mod.replace(".*", f".{base_type}")
                if potential_fqn in self.symbol_table.class_index:
                    resolved = potential_fqn
                    break

            if resolved is None and exact_entry is not None:
                resolved = exact_entry[0]
        else:
            for imp in file_symbols.imports:
                if imp.module.endswith(f".{base_type}"):
                    resolved = imp.module
                    break
                if imp.is_wildcard:
                    potential_fqn = imp.module.replace(".*", f".{base_type}")
                    if potential_fqn in self.symbol_table.class_index:
                        resolved = potential_fqn
                        break

        if resolved is None and file_symbols.package:
            local_fqn = f"{file_symbols.package}.{base_type}"
            if local_fqn in self.symbol_table.class_index:
                resolved = local_fqn

        self._resolve_type_cache[cache_key] = resolved
        return resolved

    def get_wikilink(self, type_name: str, file_symbols: FileSymbols) -> str:
        """Get a WikiLink for a type if it exists in the codebase."""
        fqn = self.resolve_type(type_name, file_symbols)
        if fqn:
            cls = self.symbol_table.class_index.get(fqn)
            if cls:
                return f"[[{cls.name}]]"

        return f"`{type_name}`"

    def get_class_link(self, class_name: str) -> str:
        """Get a WikiLink for a class by name."""
        self._ensure_indexes()
        if class_name in self._class_names:
            return f"[[{class_name}]]"

        return f"`{class_name}`"

    def get_method_link(self, class_name: str, method_name: str) -> str:
        """Get a WikiLink to a specific method."""
        self._ensure_indexes()
        if class_name in self._class_names:
            return f"[[{class_name}#{method_name}]]"

        return f"`{class_name}.{method_name}()`"

    def find_callers(self, class_name: str, method_name: str) -> list[tuple[str, str]]:
        """Find all methods that call the given method (basic text search)."""
        callers = []
        target = f"{method_name}("

        for file_symbols in self.symbol_table.files.values():
            for cls in file_symbols.classes:
                for method in cls.methods:
                    if target in method.source_code and not (
                        cls.name == class_name and method.name == method_name
                    ):
                        callers.append((cls.name, method.name))

        return callers

    def find_usages(self, class_name: str) -> list[tuple[str, str]]:
        """Find all places where a class is used."""
        self._ensure_indexes()
        if "." not in class_name:
            return list(self._usages_by_class.get(class_name, ()))

        usages = []
        for file_symbols in self.symbol_table.files.values():
            for imp in file_symbols.imports:
                if imp.module.endswith(f".{class_name}"):
                    for cls in file_symbols.classes:
                        usages.append((cls.name, "imports"))
                        break

        return usages
