"""Main pipeline orchestrator for docmaker."""

import json
import logging
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn

from docmaker.cache import CacheManager
from docmaker.config import DocmakerConfig
from docmaker.crawler import FileCrawler
from docmaker.generator.markdown import MarkdownGenerator
from docmaker.llm import FileClassifier, Summarizer
from docmaker.models import FileCategory, FileSymbols, SourceFile, SymbolTable
from docmaker.parser.registry import get_parser_registry

logger = logging.getLogger(__name__)


class Pipeline:
    """Orchestrates the complete code-to-documentation pipeline."""

    def __init__(self, config: DocmakerConfig, console: Console | None = None):
        self.config = config
        self.console = console or Console()
        self.crawler = FileCrawler(config)
        self.classifier = FileClassifier(config.llm)
        self.summarizer = Summarizer(config.llm)
        self.cache = CacheManager(config.source_dir / config.cache_file)
        self.parser_registry = get_parser_registry()
        self.symbol_table = SymbolTable()

    def _output_signature(self) -> str:
        """Build a stable signature of output settings that affect rendered docs."""
        out = self.config.output
        payload = {
            "output_dir": out.output_dir.resolve().as_posix(),
            "mirror_source_structure": out.mirror_source_structure,
            "include_source_snippets": out.include_source_snippets,
            "max_snippet_lines": out.max_snippet_lines,
            "generate_index": out.generate_index,
            "generate_moc": out.generate_moc,
        }
        return json.dumps(payload, sort_keys=True)

    def _safe_unlink_in_output(self, path: Path) -> None:
        """Remove a generated file only if it resolves inside output_dir."""
        output_root = self.config.output.output_dir.resolve()
        try:
            resolved = path.resolve()
            resolved.relative_to(output_root)
        except (ValueError, OSError):
            return

        if resolved.exists() and resolved.is_file():
            try:
                resolved.unlink()
            except OSError as exc:
                logger.warning("Failed to remove stale doc %s: %s", resolved, exc)

    @staticmethod
    def _short_import_names(modules: list[str]) -> set[str]:
        """Extract non-wildcard short class names from dotted import module strings."""
        names: set[str] = set()
        for mod in modules:
            if "." in mod:
                short = mod.rsplit(".", 1)[1]
                if short and short != "*":
                    names.add(short)
        return names

    def _get_cached_file_footprint(self, rel_path: str) -> tuple[set[str], str | None, set[str]]:
        """Return (defined_classes, first_class_name, imported_short_names) from cache."""
        entry = self.cache.get_entry(rel_path)
        if not entry or not isinstance(entry.symbols, dict):
            return set(), None, set()

        raw_classes = entry.symbols.get("classes", [])
        raw_imports = entry.symbols.get("imports", [])
        classes = [
            c["name"]
            for c in (raw_classes if isinstance(raw_classes, list) else [])
            if isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"]
        ]
        first_class = classes[0] if classes else None
        imports = self._short_import_names(
            [
                imp["module"]
                for imp in (raw_imports if isinstance(raw_imports, list) else [])
                if isinstance(imp, dict) and isinstance(imp.get("module"), str)
            ]
        )
        return set(classes), first_class, imports

    def _get_live_file_footprint(
        self, file_symbols: FileSymbols | None
    ) -> tuple[set[str], str | None, set[str]]:
        """Return (defined_classes, first_class_name, imported_short_names) from live symbols."""
        if file_symbols is None:
            return set(), None, set()

        classes = [cls.name for cls in file_symbols.classes]
        first_class = classes[0] if classes else None
        imports = self._short_import_names([imp.module for imp in file_symbols.imports])
        return set(classes), first_class, imports

    def _compute_affected_files(
        self,
        changed_paths: set[Path],
        touched_defined_classes: set[str],
        touched_imported_classes: set[str],
    ) -> set[Path]:
        """Compute files whose docs must be regenerated to keep WikiLinks/Used By accurate."""
        affected: set[Path] = {p for p in changed_paths if p in self.symbol_table.files}

        if not touched_defined_classes and not touched_imported_classes:
            return affected

        for file_path, fs in self.symbol_table.files.items():
            if file_path in affected:
                continue

            if touched_imported_classes and any(
                cls.name in touched_imported_classes for cls in fs.classes
            ):
                affected.add(file_path)
                continue

            if touched_defined_classes:
                for imp in fs.imports:
                    if "." in imp.module:
                        short = imp.module.rsplit(".", 1)[1]
                        if short in touched_defined_classes:
                            affected.add(file_path)
                            break

        return affected

    def _cleanup_stale_mocs(self, previous_mocs: list[str], current_generated: list[Path]) -> None:
        """Remove MOC files from a prior run that are no longer part of the vault."""
        if not previous_mocs:
            return
        output_root = self.config.output.output_dir.resolve()
        current_rel: set[str] = set()
        for path in current_generated:
            try:
                current_rel.add(path.resolve().relative_to(output_root).as_posix())
            except ValueError:
                pass

        for old_moc in previous_mocs:
            if old_moc not in current_rel:
                self._safe_unlink_in_output(output_root / old_moc)

    def _collect_moc_rel_paths(self, generated: list[Path]) -> list[str]:
        """Return output-dir-relative POSIX paths of generated MOC pages."""
        output_root = self.config.output.output_dir.resolve()
        mocs: list[str] = []
        for path in generated:
            if path.name.startswith("MOC - "):
                try:
                    mocs.append(path.resolve().relative_to(output_root).as_posix())
                except ValueError:
                    pass
        return sorted(mocs)

    def run(self, incremental: bool = False) -> list[Path]:
        """Run the complete pipeline."""
        self.console.print("\n[bold blue]Docmaker - Code to Knowledge Pipeline[/bold blue]\n")

        files = self._crawl_files(use_cache=incremental)
        if not files:
            if incremental:
                cache_data = self.cache.load()
                deleted = self.cache.get_deleted_files([])
                if deleted:
                    self._remove_deleted_files(deleted)
                    self._cleanup_empty_vault(cache_data.moc_paths)
                    self.cache.set_output_metadata(self._output_signature(), [])
                    self.cache.save()
            self.console.print("[yellow]No source files found.[/yellow]")
            return []

        if incremental:
            return self._run_incremental(files)

        files = self._classify_files(files)

        relevant_files = [
            f for f in files if f.category not in (FileCategory.IGNORE, FileCategory.TEST)
        ]

        self._parse_files(relevant_files)

        self._summarize_symbols()

        generated = self._generate_docs()

        self._update_cache(files, generated=generated)

        self._print_summary(files, generated)

        return generated

    def _run_incremental(self, all_files: list[SourceFile]) -> list[Path]:
        """Run incremental update while preserving a complete symbol table and vault indexes."""
        cache_data = self.cache.load()
        previous_mocs = list(cache_data.moc_paths)
        current_sig = self._output_signature()
        output_sig_changed = bool(
            cache_data.output_signature and cache_data.output_signature != current_sig
        )

        changed = self.cache.get_changed_files(all_files)
        deleted = self.cache.get_deleted_files(all_files)

        if deleted:
            self.console.print(f"[yellow]Detected {len(deleted)} deleted files[/yellow]")

        self.console.print(
            f"[cyan]Incremental mode: {len(changed)}/{len(all_files)} files changed[/cyan]"
        )

        if not changed and not deleted and not output_sig_changed:
            self.console.print("[green]All files are up to date.[/green]")
            return []

        changed_rel_keys = {f.relative_path.as_posix() for f in changed}
        unchanged = [f for f in all_files if f.relative_path.as_posix() not in changed_rel_keys]

        # Capture per-file symbol footprint before updating or deleting cache entries
        old_footprints: dict[str, tuple[set[str], str | None, set[str]]] = {
            rel_key: self._get_cached_file_footprint(rel_key)
            for rel_key in (changed_rel_keys | set(deleted))
        }

        # Remove stale generated markdown files and cache entries for deleted source files
        if deleted:
            self._remove_deleted_files(deleted)

        # Restore cached symbols for unchanged files (falling back to parsing if v1 cache)
        fallback_parse: list[SourceFile] = []
        for sf in unchanged:
            entry = self.cache.get_entry(sf.relative_path)
            if entry is not None:
                try:
                    sf.category = FileCategory(entry.category)
                except ValueError:
                    pass
            if sf.category in (FileCategory.IGNORE, FileCategory.TEST):
                continue
            if not self.parser_registry.can_parse(sf):
                continue

            cached_syms = self.cache.get_cached_symbols(sf)
            if cached_syms is not None:
                self.symbol_table.add_file_symbols(cached_syms)
            else:
                fallback_parse.append(sf)

        # Classify, parse, and summarize only changed files (plus fallback parses without re-LLM)
        classified_changed = self._classify_files(changed) if changed else []
        relevant_changed = [
            f
            for f in classified_changed
            if f.category not in (FileCategory.IGNORE, FileCategory.TEST)
        ]

        to_parse = relevant_changed + fallback_parse
        if to_parse:
            self._parse_files(to_parse)

        changed_paths = {f.path for f in relevant_changed}
        if changed_paths:
            self._summarize_symbols(only_files=changed_paths)

        # Compute exact symmetric-difference symbol/import deltas for cross-file invalidation
        changed_by_rel = {f.relative_path.as_posix(): f for f in classified_changed}
        touched_defined: set[str] = set()
        touched_imported: set[str] = set()
        for rel_key, (old_classes, old_first, old_imports) in old_footprints.items():
            sf = changed_by_rel.get(rel_key)
            live_fs = self.symbol_table.files.get(sf.path) if sf is not None else None
            new_classes, new_first, new_imports = self._get_live_file_footprint(live_fs)

            touched_defined |= old_classes ^ new_classes
            touched_imported |= old_imports ^ new_imports
            if old_first != new_first:
                touched_imported |= old_imports | new_imports

        # If a changed file became IGNORE/TEST, remove its previously generated doc
        for sf in classified_changed:
            if sf.category in (FileCategory.IGNORE, FileCategory.TEST):
                old_out = self.cache.get_output_path(sf.relative_path)
                if old_out:
                    self._safe_unlink_in_output(self.config.output.output_dir / old_out)

        if not self.symbol_table.files:
            self._cleanup_empty_vault(previous_mocs)
            self._update_cache(classified_changed + fallback_parse, generated=[])
            self._print_summary(classified_changed, [])
            return []

        only_files = (
            None
            if output_sig_changed
            else self._compute_affected_files(
                changed_paths,
                touched_defined,
                touched_imported,
            )
        )

        generated = self._generate_docs(only_files=only_files)
        self._cleanup_stale_mocs(previous_mocs, generated)

        self._update_cache(classified_changed + fallback_parse, generated=generated)
        self._print_summary(classified_changed, generated)
        return generated

    def _remove_deleted_files(self, deleted_rel_paths: list[str]) -> None:
        """Remove stale markdown outputs and cache entries for deleted source files."""
        output_dir = self.config.output.output_dir
        for rel_str in deleted_rel_paths:
            cached_out = self.cache.get_output_path(rel_str)
            if cached_out:
                self._safe_unlink_in_output(output_dir / cached_out)
            else:
                rel_path = Path(rel_str)
                md_name = rel_path.stem + ".md"
                fallback_out = (
                    output_dir / rel_path.parent / md_name
                    if self.config.output.mirror_source_structure
                    else output_dir / md_name
                )
                self._safe_unlink_in_output(fallback_out)
            self.cache.remove_file(Path(rel_str))

    def _cleanup_empty_vault(self, previous_mocs: list[str]) -> None:
        """Remove top-level index/endpoint/MOC files when no documented files remain."""
        output_dir = self.config.output.output_dir
        for name in ("index.md", "endpoints.md"):
            self._safe_unlink_in_output(output_dir / name)
        for old_moc in previous_mocs:
            self._safe_unlink_in_output(output_dir / old_moc)

    def _crawl_files(self, use_cache: bool = False) -> list[SourceFile]:
        """Crawl the source directory for files."""
        with self.console.status("[bold green]Scanning repository..."):
            files = self.crawler.crawl(cache=self.cache if use_cache else None)
            self.console.print(f"[green]OK[/green] Found {len(files)} source files")
        return files

    def _filter_changed_files(self, files: list[SourceFile]) -> list[SourceFile]:
        """Filter to only changed files (incremental mode)."""
        changed = self.cache.get_changed_files(files)
        deleted = self.cache.get_deleted_files(files)

        if deleted:
            self.console.print(f"[yellow]Detected {len(deleted)} deleted files[/yellow]")
            for path in deleted:
                self.cache.remove_file(Path(path))

        self.console.print(
            f"[cyan]Incremental mode: {len(changed)}/{len(files)} files changed[/cyan]"
        )
        return changed

    def _classify_files(self, files: list[SourceFile]) -> list[SourceFile]:
        """Classify files using heuristics and optionally LLM."""
        if not self.config.llm.enabled:
            self.console.print("[dim]LLM classification disabled, using heuristics only[/dim]")
            return files

        if not self.classifier.is_llm_available():
            self.console.print("[yellow]Warning: LLM not available, using heuristics only[/yellow]")
            return files

        unknown_files = [f for f in files if f.category == FileCategory.UNKNOWN]
        if not unknown_files:
            return files

        self.console.print(f"[cyan]Classifying {len(unknown_files)} files with LLM...[/cyan]")

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=self.console,
        ) as progress:
            task = progress.add_task("Classifying...", total=len(unknown_files))

            for file in unknown_files:
                file.category = self.classifier.classify(file)
                progress.advance(task)

        return files

    def _parse_files(self, files: list[SourceFile]) -> None:
        """Parse files and extract symbols."""
        parseable = [f for f in files if self.parser_registry.can_parse(f)]

        if not parseable:
            self.console.print("[yellow]No parseable files found[/yellow]")
            return

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=self.console,
        ) as progress:
            task = progress.add_task("Parsing files...", total=len(parseable))

            for file in parseable:
                symbols = self.parser_registry.parse(file)
                if symbols:
                    self.symbol_table.add_file_symbols(symbols)
                progress.advance(task)

        self.console.print(
            f"[green]OK[/green] Parsed {len(self.symbol_table.files)} files, "
            f"found {len(self.symbol_table.class_index)} classes, "
            f"{len(self.symbol_table.endpoint_index)} endpoints"
        )

    def _summarize_symbols(self, only_files: set[Path] | None = None) -> None:
        """Generate LLM summaries for classes and methods."""
        if not self.config.llm.enabled:
            self.console.print("[dim]LLM summarization disabled[/dim]")
            return

        if not self.summarizer.is_llm_available():
            self.console.print(
                "[yellow]Warning: LLM not available, skipping summarization[/yellow]"
            )
            return

        target_symbols: list[FileSymbols] = [
            fs
            for path, fs in self.symbol_table.files.items()
            if only_files is None or path in only_files
        ]
        if not target_symbols:
            return

        total_classes = sum(len(fs.classes) for fs in target_symbols)
        total_methods = sum(len(m.methods) for fs in target_symbols for m in fs.classes) + sum(
            len(fs.functions) for fs in target_symbols
        )

        self.console.print(
            f"[cyan]Generating LLM summaries for {total_classes} classes "
            f"and {total_methods} methods...[/cyan]"
        )

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=self.console,
        ) as progress:
            task = progress.add_task("Summarizing...", total=total_classes + total_methods)

            for file_symbols in target_symbols:
                language = file_symbols.file.language.value
                for cls in file_symbols.classes:
                    summary = self.summarizer.summarize_class(cls, language)
                    if summary:
                        cls.summary = summary
                    progress.advance(task)

                    for method in cls.methods:
                        summary = self.summarizer.summarize_method(method, cls.name, language)
                        if summary:
                            method.summary = summary
                        progress.advance(task)

                for func in file_symbols.functions:
                    summary = self.summarizer.summarize_method(func, "(module-level)", language)
                    if summary:
                        func.summary = summary
                    progress.advance(task)

        class_summaries = sum(1 for fs in target_symbols for cls in fs.classes if cls.summary)
        method_summaries = sum(
            1 for fs in target_symbols for cls in fs.classes for m in cls.methods if m.summary
        ) + sum(1 for fs in target_symbols for f in fs.functions if f.summary)

        self.console.print(
            f"[green]OK[/green] Generated {class_summaries} class summaries "
            f"and {method_summaries} method summaries"
        )

    def _generate_docs(self, only_files: set[Path] | None = None) -> list[Path]:
        """Generate markdown documentation."""
        if not self.symbol_table.files:
            self.console.print("[yellow]No symbols to document[/yellow]")
            return []

        generator = MarkdownGenerator(self.config.output, self.symbol_table)

        with self.console.status("[bold green]Generating documentation..."):
            generated = generator.generate_all(only_files=only_files)

        self.console.print(f"[green]OK[/green] Generated {len(generated)} documentation files")
        return generated

    def _update_cache(self, files: list[SourceFile], generated: list[Path] | None = None) -> None:
        """Update the cache with processed files, symbols, and output metadata."""
        generator = MarkdownGenerator(self.config.output, self.symbol_table)
        output_root = self.config.output.output_dir.resolve()

        for file in files:
            symbols = self.symbol_table.files.get(file.path)
            rel_out: Path | None = None
            if symbols is not None:
                out_path = generator.get_output_path(symbols).resolve()
                try:
                    rel_out = out_path.relative_to(output_root)
                except ValueError:
                    rel_out = None
            self.cache.update_file(file, symbols=symbols, output_path=rel_out)

        if generated is not None:
            self.cache.set_output_metadata(
                self._output_signature(),
                self._collect_moc_rel_paths(generated),
            )

        self.cache.save()

    def _print_summary(self, files: list[SourceFile], generated: list[Path]) -> None:
        """Print a summary of the pipeline run."""
        self.console.print("\n[bold]Summary:[/bold]")
        self.console.print(f"  • Source files processed: {len(files)}")
        self.console.print(f"  • Classes documented: {len(self.symbol_table.class_index)}")
        self.console.print(f"  • Endpoints documented: {len(self.symbol_table.endpoint_index)}")
        self.console.print(f"  • Markdown files generated: {len(generated)}")
        self.console.print(f"  • Output directory: {self.config.output.output_dir.resolve()}")
        self.console.print("\n[bold green]Documentation generated successfully![/bold green]\n")
